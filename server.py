# -*- coding: utf-8 -*-
"""本地 HTTP 服务：静态页面 + JSON API（只监听 127.0.0.1）。

前端是 web/ 下的单页应用；这里把录音、识别、纪要的能力暴露成接口。
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import socket
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common import (BASE_DIR, LLMClient, ensure_com, fmt_ts, get_logger,
                    load_config, resolve_path)
from session_manager import LiveSession, initials_of, level_pct

LOG = get_logger("server")
WEB_DIR = os.path.join(BASE_DIR, "web")

AUDIO_EXT = (".wav", ".mp3", ".m4a", ".ogg")


# ------------------------------------------------------------------ 全局状态

class App:
    def __init__(self):
        self.cfg = load_config()
        self.session: LiveSession | None = None
        self.probes: dict[str, object] = {}   # device_id -> LevelProbe
        self.probe_lock = threading.Lock()
        self.last_session_dir: str | None = None
        self.jobs: dict[str, dict] = {}   # session_id -> 后台任务状态
        self.lock = threading.Lock()

    # ---- 配置
    def out_root(self) -> str:
        return resolve_path(self.cfg.get("audio", {}).get("output_dir", "recordings"))

    def reload_cfg(self):
        self.cfg = load_config()

    def save_cfg(self, patch: dict) -> dict:
        """把界面提交的设置合并进 config.json（只动认识的键）。"""
        path = os.path.join(BASE_DIR, "config.json")
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        def put(section, key, value):
            raw.setdefault(section, {})[key] = value

        llm = patch.get("llm") or {}
        for k in ("base_url", "model", "proxy", "detail", "output_language",
                  "custom_prompt", "temperature"):
            if k in llm:
                put("llm", k, llm[k])
        if llm.get("api_key") and "…" not in llm["api_key"] and "*" not in llm["api_key"]:
            put("llm", "api_key", llm["api_key"])
        if "correct_terms" in llm:
            put("llm", "correct_terms", bool(llm["correct_terms"]))
        if "live_insights" in llm:
            put("llm", "live_insights", bool(llm["live_insights"]))
        if "auto_actions" in llm:
            put("llm", "auto_actions", bool(llm["auto_actions"]))
        if "auto_issues" in llm:
            put("llm", "auto_issues", bool(llm["auto_issues"]))

        asr = patch.get("asr") or {}
        for k in ("backend", "language", "cpu_threads"):
            if k in asr:
                put("asr", k, asr[k])

        audio = patch.get("audio") or {}
        for k in ("output_dir", "sample_rate"):
            if k in audio:
                put("audio", k, audio[k])

        dia = patch.get("diarization") or {}
        for k in ("threshold", "diarize_mic", "num_speakers"):
            if k in dia:
                put("diarization", k, dia[k])

        rt = patch.get("realtime") or {}
        for k in ("enabled", "speaker_threshold", "max_segment_seconds", "min_silence_seconds"):
            if k in rt:
                put("realtime", k, rt[k])

        spk = patch.get("speakers") or {}
        for k in ("mic_label", "remote_prefix"):
            if k in spk:
                put("speakers", k, spk[k])

        if "hotwords" in patch:
            raw["hotwords"] = [w.strip() for w in patch["hotwords"] if str(w).strip()]

        ui = patch.get("ui") or {}
        for k in ("subtitle", "font_size", "auto_summary"):
            if k in ui:
                raw.setdefault("ui", {})[k] = ui[k]

        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        self.cfg = load_config()
        return raw


APP = App()


# ------------------------------------------------------------------ 会话读取

def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _utterances_of(d: str) -> list[dict]:
    tj = _read_json(os.path.join(d, "transcript.json"))
    if tj and isinstance(tj.get("utterances"), list):
        out = []
        for u in tj["utterances"]:
            out.append({"start": float(u.get("start", 0)), "end": float(u.get("end", 0)),
                        "speaker": u.get("speaker", "?"), "text": u.get("text", ""),
                        "track": u.get("track", "")})
        return out
    # 退而求其次：用实时转写的 jsonl
    out = []
    p = os.path.join(d, "realtime.jsonl")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                out.append({"start": float(o.get("t", 0)), "end": float(o.get("end", 0)),
                            "speaker": o.get("speaker", "?"), "text": o.get("text", ""),
                            "track": o.get("track", "")})
    return out


def _speaker_stats(utts: list[dict]) -> list[dict]:
    order: list[str] = []
    sec: dict[str, float] = {}
    count: dict[str, int] = {}
    for u in utts:
        s = u.get("speaker", "?")
        if s not in sec:
            order.append(s)
            sec[s] = 0.0
            count[s] = 0
        sec[s] += max(0.0, float(u.get("end", 0)) - float(u.get("start", 0)))
        count[s] += 1
    total = sum(sec.values()) or 1.0
    from session_manager import PALETTE
    return [{
        "name": s,
        "initials": initials_of(s),
        "color": PALETTE[i % len(PALETTE)],
        "seconds": round(sec[s], 1),
        "percent": round(100.0 * sec[s] / total, 1),
        "count": count[s],
    } for i, s in enumerate(order)]


def session_meta(d: str) -> dict:
    name = os.path.basename(d)
    sj = _read_json(os.path.join(d, "session.json"), {}) or {}
    utts = _utterances_of(d)
    struct = _read_json(os.path.join(d, "summary.json"))
    speakers = _speaker_stats(utts)
    tracks = sj.get("tracks", {}) or {}
    duration = 0.0
    for t in tracks.values():
        duration = max(duration, float(t.get("seconds", 0) or 0))
    if duration <= 0 and utts:
        duration = max(u["end"] for u in utts)
    devices = [t.get("device", "") for t in tracks.values() if t.get("device")]
    source = "本机录音"
    if any("Teams" in x for x in devices):
        source = "Microsoft Teams"
    return {
        "id": name,
        "dir": d,
        "title": sj.get("title") or name,
        "started_at": sj.get("started_at") or time.strftime("%Y-%m-%d %H:%M:%S",
                                                           time.localtime(os.path.getmtime(d))),
        "duration": round(duration, 1),
        "speakers": speakers,
        "speaker_count": len(speakers),
        "utterance_count": len(utts),
        "has_transcript": bool(utts),
        "has_summary": struct is not None,
        "source": source,
        "devices": devices,
        "tags": ["会议"],
        "preview": (utts[0]["text"][:40] if utts else ""),
    }


def list_sessions(q: str = "", sort: str = "recent") -> list[dict]:
    root = APP.out_root()
    out = []
    if not os.path.isdir(root):
        return out
    for name in os.listdir(root):
        d = os.path.join(root, name)
        if not os.path.isdir(d) or name.startswith("."):
            continue
        if not (os.path.exists(os.path.join(d, "session.json"))
                or os.path.exists(os.path.join(d, "realtime.jsonl"))):
            continue
        try:
            m = session_meta(d)
        except Exception as e:
            LOG.warning("读取会话 %s 失败：%s", name, e)
            continue
        if q:
            ql = q.lower()
            hay = " ".join([m["title"], " ".join(s["name"] for s in m["speakers"]), m["preview"]]).lower()
            if ql not in hay:
                # 再搜全文
                utts = _utterances_of(d)
                if not any(ql in u["text"].lower() for u in utts):
                    continue
        out.append(m)
    if sort == "duration":
        out.sort(key=lambda m: -m["duration"])
    elif sort == "title":
        out.sort(key=lambda m: m["title"])
    else:
        out.sort(key=lambda m: m["started_at"], reverse=True)
    return out


def session_detail(sid: str) -> dict:
    d = os.path.join(APP.out_root(), sid)
    if not os.path.isdir(d):
        raise FileNotFoundError(sid)
    m = session_meta(d)
    utts = _utterances_of(d)
    sj = _read_json(os.path.join(d, "session.json"), {}) or {}
    names = sj.get("speaker_names") or {}
    for u in utts:
        u["speaker"] = names.get(u["speaker"], u["speaker"])
    struct = _read_json(os.path.join(d, "summary.json"))
    md = ""
    p = os.path.join(d, "summary.md")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            md = f.read()
    files = []
    for fn in sorted(os.listdir(d)):
        if fn.lower().endswith(AUDIO_EXT):
            files.append({"name": fn, "url": f"/media/{urllib.parse.quote(sid)}/{urllib.parse.quote(fn)}"})
    m.update({
        "utterances": utts,
        "summary": struct,
        "summary_md": md,
        "audio": files,
        "markers": sj.get("markers", []),
        "speaker_names": names,
        "job": APP.jobs.get(sid),
    })
    return m


# ------------------------------------------------------------------ 后台任务

def start_job(sid: str, fn):
    APP.jobs[sid] = {"running": True, "progress": "准备中…", "done": False, "error": None}

    def run():
        try:
            fn(lambda m: APP.jobs[sid].update({"progress": m}))
            APP.jobs[sid]["done"] = True
        except Exception as e:
            LOG.error("任务 %s 失败：%s\n%s", sid, e, traceback.format_exc())
            APP.jobs[sid]["error"] = str(e)
            APP.jobs[sid]["done"] = True
        finally:
            APP.jobs[sid]["running"] = False

    threading.Thread(target=run, daemon=True).start()


def reprocess(sid: str, do_summary: bool = True, do_correct: bool = True):
    d = os.path.join(APP.out_root(), sid)
    if not os.path.isdir(d):
        raise FileNotFoundError(sid)

    def work(say):
        from transcribe import process_session
        from insights import structured_summary, struct_to_markdown
        cfg = APP.cfg
        res = process_session(cfg, d, do_summary=False, do_correct=do_correct, progress=say)
        utts = res["utterances"]
        sj = _read_json(os.path.join(d, "session.json"), {}) or {}
        names = sj.get("speaker_names") or {}
        for u in utts:
            u["speaker"] = names.get(u["speaker"], u["speaker"])
        meta = {"title": sj.get("title") or sid, "started_at": sj.get("started_at", ""),
                "duration": res["meta"].get("duration", 0)}
        with open(os.path.join(d, "transcript.json"), "w", encoding="utf-8") as f:
            json.dump({"meta": meta, "utterances": utts}, f, ensure_ascii=False, indent=2)
        lines = ["# 会议文字稿", "", f"- 会议：{meta['title']}", f"- 时间：{meta['started_at']}", ""]
        for u in utts:
            lines.append(f"[{fmt_ts(u['start'])}] **{u['speaker']}**：{u['text']}")
        with open(os.path.join(d, "transcript.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

        if do_summary:
            client = LLMClient(cfg)
            if not client.enabled:
                raise RuntimeError("未配置 LLM（设置 → AI 模型设置）")
            llm = cfg.get("llm", {})
            struct = structured_summary(client, utts, detail=llm.get("detail", "standard"),
                                        language=llm.get("output_language", "auto"),
                                        custom_prompt=llm.get("custom_prompt", ""), progress=say)
            with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as f:
                json.dump(struct, f, ensure_ascii=False, indent=2)
            with open(os.path.join(d, "summary.md"), "w", encoding="utf-8") as f:
                f.write(struct_to_markdown(struct, meta))

    start_job(sid, work)


def regenerate_summary(sid: str):
    d = os.path.join(APP.out_root(), sid)
    utts = _utterances_of(d)
    if not utts:
        raise RuntimeError("这个会议还没有文字稿，先做一次转写")

    def work(say):
        from insights import structured_summary, struct_to_markdown
        cfg = APP.cfg
        client = LLMClient(cfg)
        if not client.enabled:
            raise RuntimeError("未配置 LLM（设置 → AI 模型设置）")
        llm = cfg.get("llm", {})
        sj = _read_json(os.path.join(d, "session.json"), {}) or {}
        struct = structured_summary(client, utts, detail=llm.get("detail", "standard"),
                                    language=llm.get("output_language", "auto"),
                                    custom_prompt=llm.get("custom_prompt", ""), progress=say)
        with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(struct, f, ensure_ascii=False, indent=2)
        meta = {"title": sj.get("title") or sid, "started_at": sj.get("started_at", ""),
                "duration": max((u["end"] for u in utts), default=0)}
        with open(os.path.join(d, "summary.md"), "w", encoding="utf-8") as f:
            f.write(struct_to_markdown(struct, meta))

    start_job(sid, work)


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "MeetingNotes/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):        # 静音访问日志
        pass

    def _trace(self, msg: str):
        """把关键动作写进 logs/app.log，方便排查"界面点了没反应"之类的问题。"""
        try:
            d = os.path.join(BASE_DIR, "logs")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "app.log"), "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
        except Exception:
            pass

    # ---- 基础
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _err(self, msg, code=400):
        self._json({"ok": False, "error": str(msg)}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ---- 路由
    def do_GET(self):
        try:
            ensure_com()
            u = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(u.path)
            qs = urllib.parse.parse_qs(u.query)
            if path.startswith("/api/"):
                return self._api_get(path, qs)
            if path.startswith("/media/"):
                return self._media(path)
            return self._static(path)
        except Exception as e:
            LOG.error("GET %s 出错：%s\n%s", self.path, e, traceback.format_exc())
            self._err(e, 500)

    def do_POST(self):
        try:
            ensure_com()
            u = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(u.path)
            body = self._body()
            if path.startswith("/api/"):
                self._trace(f"POST {path}")
                return self._api_post(path, body)
            self._err("not found", 404)
        except Exception as e:
            self._trace(f"POST {self.path} 出错：{e}")
            LOG.error("POST %s 出错：%s\n%s", self.path, e, traceback.format_exc())
            self._err(e, 500)

    # ---- 静态
    def _static(self, path):
        rel = path.lstrip("/") or "index.html"
        if rel.startswith("web/"):
            rel = rel[4:]
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(os.path.normpath(WEB_DIR)) or not os.path.isfile(full):
            return self._err("not found", 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith(("text/", "application/javascript", "application/json")):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            data = f.read()
        self._send(200, data, ctype)

    # ---- 音频（支持 Range，浏览器才能拖进度）
    def _media(self, path):
        parts = path.split("/")
        if len(parts) < 4:
            return self._err("bad path", 400)
        sid, fn = parts[2], parts[3]
        full = os.path.normpath(os.path.join(APP.out_root(), sid, fn))
        root = os.path.normpath(APP.out_root())
        if not full.startswith(root) or not os.path.isfile(full):
            return self._err("not found", 404)
        size = os.path.getsize(full)
        ctype = mimetypes.guess_type(full)[0] or "audio/wav"
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            start = int(m.group(1)) if m and m.group(1) else 0
            end = int(m.group(2)) if m and m.group(2) else size - 1
            end = min(end, size - 1)
            if start > end:
                return self._err("range", 416)
            with open(full, "rb") as f:
                f.seek(start)
                data = f.read(end - start + 1)
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        with open(full, "rb") as f:
            data = f.read()
        self._send(200, data, ctype, {"Accept-Ranges": "bytes"})

    # ---- GET API
    def _api_get(self, path, qs):
        if path == "/api/bootstrap":
            from voice_record import list_devices, pick_default
            loopbacks, mics = list_devices()
            llm = APP.cfg.get("llm", {})
            return self._json({
                "ok": True,
                "devices": {
                    "loopbacks": [{"id": d["id"], "name": d["name"]} for d in loopbacks],
                    "mics": [{"id": d["id"], "name": d["name"]} for d in mics],
                    "default_sys": (pick_default(loopbacks, "speaker") or {}).get("id"),
                    "default_mic": (pick_default(mics, "microphone") or {}).get("id"),
                },
                "llm": {"enabled": bool(llm.get("base_url") and llm.get("api_key") and llm.get("model")),
                        "model": llm.get("model", ""), "base_url": llm.get("base_url", "")},
                "state": APP.session.snapshot() if APP.session else None,
                "sessions": list_sessions(),
                "output_dir": APP.out_root(),
            })

        if path == "/api/devices":
            from voice_record import list_devices, pick_default
            loopbacks, mics = list_devices()
            return self._json({
                "ok": True,
                "loopbacks": [{"id": d["id"], "name": d["name"]} for d in loopbacks],
                "mics": [{"id": d["id"], "name": d["name"]} for d in mics],
                "default_sys": (pick_default(loopbacks, "speaker") or {}).get("id"),
                "default_mic": (pick_default(mics, "microphone") or {}).get("id"),
            })

        if path == "/api/devices/probe/level":
            dev_id = (qs.get("id") or [""])[0]
            with APP.probe_lock:
                p = APP.probes.get(dev_id)
            if p is None:
                return self._json({"ok": True, "level": 0, "peak": 0, "error": None})
            lv, pk = p.snapshot()
            return self._json({"ok": True, "level": level_pct(lv), "peak": round(pk, 4),
                               "error": p.error})

        if path == "/api/state":
            since = int((qs.get("since") or ["0"])[0])
            if APP.session is None:
                return self._json({"ok": True, "state": None})
            return self._json({"ok": True, "state": APP.session.snapshot(since)})

        if path == "/api/sessions":
            q = (qs.get("q") or [""])[0]
            sort = (qs.get("sort") or ["recent"])[0]
            return self._json({"ok": True, "sessions": list_sessions(q, sort)})

        m = re.match(r"^/api/sessions/([^/]+)$", path)
        if m:
            return self._json({"ok": True, "session": session_detail(m.group(1))})

        m = re.match(r"^/api/sessions/([^/]+)/export$", path)
        if m:
            sid = m.group(1)
            fmt = (qs.get("format") or ["md"])[0]
            d = os.path.join(APP.out_root(), sid)
            if fmt == "json":
                data = json.dumps(session_detail(sid), ensure_ascii=False, indent=2).encode("utf-8")
                name, ctype = f"{sid}.json", "application/json; charset=utf-8"
            elif fmt == "txt":
                utts = _utterances_of(d)
                text = "\n".join(f"[{fmt_ts(u['start'])}] {u['speaker']}：{u['text']}" for u in utts)
                data, name, ctype = text.encode("utf-8"), f"{sid}-转写.txt", "text/plain; charset=utf-8"
            else:
                p = os.path.join(d, "summary.md")
                if os.path.exists(p):
                    with open(p, "r", encoding="utf-8") as f:
                        data = f.read().encode("utf-8")
                else:
                    from insights import struct_to_markdown
                    data = struct_to_markdown(_read_json(os.path.join(d, "summary.json"), {}) or {},
                                              session_meta(d)).encode("utf-8")
                name, ctype = f"{sid}-纪要.md", "text/markdown; charset=utf-8"
            return self._send(200, data, ctype,
                              {"Content-Disposition": f'attachment; filename="{urllib.parse.quote(name)}"'})

        if path == "/api/settings":
            return self._json({"ok": True, "settings": self._settings_payload()})

        if path == "/api/llm/models":
            return self._json(self._llm_models())

        self._err("not found", 404)

    def _settings_payload(self) -> dict:
        cfg = APP.cfg
        llm = cfg.get("llm", {})
        key = llm.get("api_key", "") or ""
        masked = (key[:6] + "…" + key[-4:]) if len(key) > 12 else ("*" * len(key))
        models_dir = resolve_path("models")
        size = 0
        for root, _dirs, files in os.walk(models_dir):
            for fn in files:
                try:
                    size += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
        return {
            "llm": {"base_url": llm.get("base_url", ""), "api_key_masked": masked,
                    "has_key": bool(key), "model": llm.get("model", ""),
                    "proxy": llm.get("proxy", ""), "detail": llm.get("detail", "standard"),
                    "output_language": llm.get("output_language", "auto"),
                    "custom_prompt": llm.get("custom_prompt", ""),
                    "correct_terms": bool(llm.get("correct_terms", True)),
                    "live_insights": bool(llm.get("live_insights", True)),
                    "auto_actions": bool(llm.get("auto_actions", True)),
                    "auto_issues": bool(llm.get("auto_issues", True)),
                    "temperature": llm.get("temperature", 0.2)},
            "asr": {"backend": cfg.get("asr", {}).get("backend", "sensevoice"),
                    "language": cfg.get("asr", {}).get("language", "auto"),
                    "cpu_threads": cfg.get("asr", {}).get("cpu_threads", 12)},
            "audio": {"output_dir": cfg.get("audio", {}).get("output_dir", "recordings"),
                      "sample_rate": cfg.get("audio", {}).get("sample_rate", 48000)},
            "diarization": {"threshold": cfg.get("diarization", {}).get("threshold", 0.5),
                            "diarize_mic": bool(cfg.get("diarization", {}).get("diarize_mic", False)),
                            "num_speakers": cfg.get("diarization", {}).get("num_speakers", -1)},
            "realtime": {"enabled": bool(cfg.get("realtime", {}).get("enabled", True)),
                         "speaker_threshold": cfg.get("realtime", {}).get("speaker_threshold", 0.55),
                         "max_segment_seconds": cfg.get("realtime", {}).get("max_segment_seconds", 12),
                         "min_silence_seconds": cfg.get("realtime", {}).get("min_silence_seconds", 0.6)},
            "speakers": {"mic_label": cfg.get("speakers", {}).get("mic_label", "我"),
                         "remote_prefix": cfg.get("speakers", {}).get("remote_prefix", "远端")},
            "hotwords": cfg.get("hotwords", []),
            "ui": cfg.get("ui", {"subtitle": True, "font_size": 15, "auto_summary": True}),
            "info": {"models_size_gb": round(size / (1024 ** 3), 2),
                     "output_dir_abs": APP.out_root(),
                     "python": os.sys.version.split()[0],
                     "session_count": len(list_sessions())},
        }

    def _llm_models(self) -> dict:
        import urllib.request
        llm = APP.cfg.get("llm", {})
        base = (llm.get("base_url") or "").rstrip("/")
        if not base:
            return {"ok": False, "error": "未配置网关地址"}
        proxy = llm.get("proxy")
        opener = (urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
                  if proxy else urllib.request.build_opener())
        try:
            req = urllib.request.Request(base + "/models",
                                         headers={"Authorization": f"Bearer {llm.get('api_key', '')}"})
            with opener.open(req, timeout=25) as r:
                body = json.loads(r.read().decode("utf-8"))
            ids = [m.get("id") for m in body.get("data", []) if m.get("id")]
            return {"ok": True, "models": ids}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---- POST API
    def _api_post(self, path, body):
        if path == "/api/session/start":
            if APP.session is not None and APP.session.ended_at is None:
                return self._err("已经有一场会议在进行中")
            # 录音前把电平探针全部停掉：同一个设备被两个流同时打开会出问题
            with APP.probe_lock:
                for p in APP.probes.values():
                    try:
                        p.stop()
                    except Exception:
                        pass
                APP.probes.clear()
            title = body.get("title") or ""
            s = LiveSession(
                APP.cfg, title=title,
                sys_id=body.get("sys_id"), mic_id=body.get("mic_id"),
                out_root=APP.out_root(),
                realtime_enabled=bool(body.get("realtime", True)),
                live_insights_enabled=bool(body.get("live_insights", True)))
            try:
                s.start()
            except Exception as e:
                LOG.error("开始录音失败：%s", e)
                return self._err(f"开始录音失败：{e}")
            APP.session = s
            return self._json({"ok": True, "state": s.snapshot()})

        if path == "/api/session/pause":
            if APP.session is None:
                return self._err("没有进行中的会议")
            APP.session.set_pause(bool(body.get("paused", True)))
            return self._json({"ok": True, "state": APP.session.snapshot()})

        if path == "/api/session/mark":
            if APP.session is None:
                return self._err("没有进行中的会议")
            m = APP.session.mark(body.get("label") or "重点")
            return self._json({"ok": True, "marker": m})

        if path == "/api/session/speaker/rename":
            if APP.session is None:
                return self._err("没有进行中的会议")
            APP.session.rename_speaker(body.get("label", ""), body.get("name", ""))
            return self._json({"ok": True, "state": APP.session.snapshot()})

        if path == "/api/session/speaker/merge":
            if APP.session is None:
                return self._err("没有进行中的会议")
            APP.session.merge_speakers(body.get("src", ""), body.get("dst", ""))
            return self._json({"ok": True, "state": APP.session.snapshot()})

        if path == "/api/session/stop":
            if APP.session is None:
                return self._err("没有进行中的会议")
            d = APP.session.stop()
            APP.last_session_dir = d
            return self._json({"ok": True, "dir": d, "state": APP.session.snapshot()})

        if path == "/api/session/new":
            APP.session = None
            return self._json({"ok": True})

        # ---- 历史会话
        m = re.match(r"^/api/sessions/([^/]+)/process$", path)
        if m:
            reprocess(m.group(1), do_summary=bool(body.get("summary", True)),
                      do_correct=bool(body.get("correct", True)))
            return self._json({"ok": True})

        m = re.match(r"^/api/sessions/([^/]+)/regenerate$", path)
        if m:
            regenerate_summary(m.group(1))
            return self._json({"ok": True})

        m = re.match(r"^/api/sessions/([^/]+)/rename$", path)
        if m:
            sid = m.group(1)
            p = os.path.join(APP.out_root(), sid, "session.json")
            sj = _read_json(p, {}) or {}
            sj["title"] = (body.get("title") or "").strip() or sj.get("title") or sid
            with open(p, "w", encoding="utf-8") as f:
                json.dump(sj, f, ensure_ascii=False, indent=2)
            return self._json({"ok": True, "title": sj["title"]})

        m = re.match(r"^/api/sessions/([^/]+)/speaker/rename$", path)
        if m:
            sid = m.group(1)
            p = os.path.join(APP.out_root(), sid, "session.json")
            sj = _read_json(p, {}) or {}
            names = sj.setdefault("speaker_names", {})
            label, name = body.get("label", ""), (body.get("name") or "").strip()
            if not label or not name:
                return self._err("参数不全")
            names[label] = name
            with open(p, "w", encoding="utf-8") as f:
                json.dump(sj, f, ensure_ascii=False, indent=2)
            # 同步改写 transcript.json 里的显示名
            tp = os.path.join(APP.out_root(), sid, "transcript.json")
            tj = _read_json(tp)
            if tj and isinstance(tj.get("utterances"), list):
                for u in tj["utterances"]:
                    if u.get("speaker") == label:
                        u["speaker"] = name
                with open(tp, "w", encoding="utf-8") as f:
                    json.dump(tj, f, ensure_ascii=False, indent=2)
            return self._json({"ok": True, "session": session_detail(sid)})

        m = re.match(r"^/api/sessions/([^/]+)/summary/edit$", path)
        if m:
            sid = m.group(1)
            d = os.path.join(APP.out_root(), sid)
            struct = body.get("summary")
            if not isinstance(struct, dict):
                return self._err("格式不对")
            from insights import struct_to_markdown
            with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as f:
                json.dump(struct, f, ensure_ascii=False, indent=2)
            with open(os.path.join(d, "summary.md"), "w", encoding="utf-8") as f:
                f.write(struct_to_markdown(struct, session_meta(d)))
            return self._json({"ok": True, "session": session_detail(sid)})

        m = re.match(r"^/api/sessions/([^/]+)/delete$", path)
        if m:
            sid = m.group(1)
            d = os.path.join(APP.out_root(), sid)
            if not os.path.isdir(d):
                return self._err("会话不存在", 404)
            trash = os.path.join(APP.out_root(), ".trash")
            os.makedirs(trash, exist_ok=True)
            dst = os.path.join(trash, f"{sid}-{time.strftime('%H%M%S')}")
            shutil.move(d, dst)
            return self._json({"ok": True, "moved_to": dst})

        m = re.match(r"^/api/sessions/([^/]+)/email$", path)
        if m:
            from insights import summary_email
            det = session_detail(m.group(1))
            if not det.get("summary"):
                return self._err("这个会议还没有纪要")
            client = LLMClient(APP.cfg)
            text = summary_email(client, det["summary"], det)
            return self._json({"ok": True, "text": text})

        m = re.match(r"^/api/sessions/([^/]+)/ask$", path)
        if m:
            from insights import ask
            det = session_detail(m.group(1))
            utts = det.get("utterances") or []
            if not utts:
                return self._err("这个会议还没有文字稿")
            from insights import transcript_text
            ctx = transcript_text(utts, limit_chars=int(APP.cfg.get("llm", {}).get("max_input_chars", 24000)))
            if det.get("summary"):
                ctx = "【纪要】\n" + json.dumps(det["summary"], ensure_ascii=False) + "\n\n【逐字稿】\n" + ctx
            text = ask(LLMClient(APP.cfg), body.get("question", ""), ctx, body.get("history"))
            return self._json({"ok": True, "text": text})

        if path == "/api/kb/search":
            q = (body.get("q") or "").strip()
            if not q:
                return self._json({"ok": True, "hits": []})
            ql = q.lower()
            hits = []
            for m in list_sessions():
                for u in _utterances_of(m["dir"]):
                    if ql in u["text"].lower():
                        hits.append({"session_id": m["id"], "title": m["title"],
                                     "started_at": m["started_at"], "speaker": u["speaker"],
                                     "start": u["start"], "text": u["text"]})
                        if len(hits) >= 200:
                            break
                if len(hits) >= 200:
                    break
            return self._json({"ok": True, "hits": hits, "query": q})

        if path == "/api/kb/ask":
            from insights import ask, transcript_text
            q = (body.get("question") or "").strip()
            if not q:
                return self._err("问题不能为空")
            ids = body.get("session_ids") or []
            ctx_parts = []
            for m in list_sessions():
                if ids and m["id"] not in ids:
                    continue
                utts = _utterances_of(m["dir"])
                if not utts:
                    continue
                ctx_parts.append(f"=== 会议《{m['title']}》（{m['started_at']}）===\n"
                                 + transcript_text(utts, limit_chars=6000))
                if len(ctx_parts) >= 6:
                    break
            if not ctx_parts:
                return self._err("没有可用的会议资料")
            text = ask(LLMClient(APP.cfg), q, "\n\n".join(ctx_parts), body.get("history"))
            return self._json({"ok": True, "text": text})

        # ---- 设备
        if path == "/api/devices/probe/start":
            from voice_record import LevelProbe, list_devices
            dev_id = body.get("id")
            loopbacks, mics = list_devices()
            dev = next((d for d in loopbacks + mics if d["id"] == dev_id), None)
            with APP.probe_lock:
                old = APP.probes.pop(dev_id, None)
                if old is not None:
                    old.stop()
                if dev is not None:
                    p = LevelProbe(dev["obj"])
                    p.start()
                    APP.probes[dev_id] = p
            return self._json({"ok": True, "found": dev is not None})

        if path == "/api/devices/probe/stop":
            dev_id = body.get("id")
            with APP.probe_lock:
                if dev_id:
                    p = APP.probes.pop(dev_id, None)
                    if p is not None:
                        p.stop()
                else:
                    for p in APP.probes.values():
                        p.stop()
                    APP.probes.clear()
            return self._json({"ok": True})

        if path == "/api/devices/play-test":
            def play():
                try:
                    from voice_record import play_test_speech
                    play_test_speech()
                except Exception as e:
                    LOG.warning("播放测试语音失败：%s", e)
            threading.Thread(target=play, daemon=True).start()
            return self._json({"ok": True})

        # ---- 设置
        if path == "/api/settings":
            APP.save_cfg(body.get("settings") or {})
            return self._json({"ok": True, "settings": self._settings_payload()})

        if path == "/api/llm/test":
            client = LLMClient(APP.cfg)
            try:
                t0 = time.time()
                reply = client.chat([{"role": "user", "content": "回复两个字：已连接"}],
                                    max_tokens=32, retries=1)
                return self._json({"ok": True, "reply": reply, "seconds": round(time.time() - t0, 2),
                                   "model": client.model})
            except Exception as e:
                return self._json({"ok": False, "error": str(e)})

        if path == "/api/quit":
            threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
            return self._json({"ok": True})

        self._err("not found", 404)


# ------------------------------------------------------------------ 启动

def free_port(preferred: int = 8765) -> int:
    for p in (preferred, 0):
        try:
            s = socket.socket()
            s.bind(("127.0.0.1", p))
            port = s.getsockname()[1]
            s.close()
            return port
        except OSError:
            continue
    return preferred


def serve(port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    return httpd
