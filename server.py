# -*- coding: utf-8 -*-
"""本地 HTTP 服务：静态页面 + JSON API（只监听 127.0.0.1）。

前端是 web/ 下的单页应用；这里把录音、识别、纪要的能力暴露成接口。
"""
from __future__ import annotations

import base64
import csv
import io
import voice_profiles as voices
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import BinaryIO

from common import (BASE_DIR, LLMClient, llm_ready, model_error_message, check_models_status, ensure_com,
                    ensure_config_file, fmt_ts, get_logger, load_config,
                    open_path_in_os, resolve_path, safe_join)
from common import realtime_backend
from meeting_notes import save_notes
from llm_providers import apply_environment, public_catalog, select_connection
from meeting_wiki import MeetingWiki, atomic, slug
from live_evidence import resolve_project
from session_manager import LiveSession, create_session_directory, initials_of, level_pct
from cloud_transcribe import api_key as transcription_key

LOG = get_logger("server")
WEB_DIR = os.path.join(BASE_DIR, "web")

AUDIO_EXT = (".wav", ".mp3", ".m4a", ".ogg")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # Legacy Base64 imports
MAX_AUDIO_BYTES = 4 * 1024**3
MAX_ATTACH_BYTES = 25 * 1024 * 1024   # 25 MB 上限（会议附件）


def parse_hotwords(data: bytes) -> list[str]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("gb18030")
        except UnicodeDecodeError:
            raise ValueError("Save the CSV as UTF-8 or GB18030.") from None
    if "\0" in text:
        raise ValueError("Choose a text CSV saved as UTF-8 or GB18030.")
    headers = {"word", "words", "hotword", "hotwords", "hot word", "term", "keyword", "热词", "词条", "关键词", "术语"}
    words = {}
    first, column = True, None
    try:
        for row in csv.reader(io.StringIO(text, newline=""), strict=True, skipinitialspace=True):
            if not any(v.strip() for v in row):
                continue
            if first:
                first = False
                column = next((i for i, v in enumerate(row) if v.strip().lower() in headers), None)
                if column is not None:
                    continue
            for cell in (row if column is None else row[column:column + 1]):
                word = cell.strip()
                if len(word) > 128 or not word.isprintable():
                    raise ValueError("Use one term per cell, up to 128 characters.")
                if word:
                    words[word] = None
    except csv.Error:
        raise ValueError("Invalid CSV. Check quotes and commas.") from None
    if not words:
        raise ValueError("No hot words found in this CSV.")
    return list(words)


def validate_replacement(old, new):
    if any(not isinstance(v, str) or not v or v != v.strip() or len(v) > 128
           or not v.isprintable() for v in (old, new)) or old == new:
        raise ValueError("Enter two different terms, each up to 128 characters.")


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

    def stop_probes(self, dev_id=None) -> bool:
        """调用方持有 probe_lock。所有设备共用两秒，超时保留探针，防止重复打开。"""
        probes = {k: p for k, p in self.probes.items() if dev_id is None or k == dev_id}
        for probe in probes.values():
            probe.stop()
        deadline = time.monotonic() + 2
        for key, probe in probes.items():
            probe.join(timeout=max(0, deadline - time.monotonic()))
            if not probe.is_alive():
                del self.probes[key]
        return self.probes.keys().isdisjoint(probes)

    # ---- 配置
    def out_root(self) -> str:
        return resolve_path(self.cfg.get("audio", {}).get("output_dir", "recordings"))

    def reload_cfg(self):
        key = self.cfg.get("_transcription_session_key", "")
        self.cfg = load_config()
        self.cfg["_transcription_session_key"] = key

    def save_cfg(self, patch: dict) -> dict:
        """把界面提交的设置合并进 config.json（只动认识的键）。"""
        path = ensure_config_file()
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        def put(section, key, value):
            if value is not None:
                raw.setdefault(section, {})[key] = value

        llm = patch.get("llm") or {}
        if "note_chars" in llm:
            limit = int(llm["note_chars"])
            if not 512 <= limit <= 24000:
                raise ValueError("Choose 512–24000 transcript characters per notes request.")
            put("llm", "note_chars", limit)
        if {"provider", "model", "base_url", "proxy", "api_key"}.intersection(llm):
            select_connection(raw.setdefault("llm", {}), llm)
        for k in ("detail", "output_language", "custom_prompt", "temperature"):
            if k in llm and llm[k] is not None:
                put("llm", k, llm[k])
        if "correct_terms" in llm and llm["correct_terms"] is not None:
            put("llm", "correct_terms", bool(llm["correct_terms"]))
        raw.get("llm", {}).pop("review_framework", None)
        if "live_insights" in llm and llm["live_insights"] is not None:
            put("llm", "live_insights", bool(llm["live_insights"]))
        if "auto_actions" in llm and llm["auto_actions"] is not None:
            put("llm", "auto_actions", bool(llm["auto_actions"]))
        if "auto_issues" in llm and llm["auto_issues"] is not None:
            put("llm", "auto_issues", bool(llm["auto_issues"]))

        asr = patch.get("asr") or {}
        session_key = (asr.get("session_key") or "").strip()
        if "cloud_refine" in asr:
            enabled = asr["cloud_refine"]
            if not isinstance(enabled, bool):
                raise ValueError("Choose a valid refinement option.")
            if enabled and not (session_key or transcription_key(self.cfg)):
                raise ValueError("Enter an OpenAI API key or set OPENAI_API_KEY first.")
            put("asr", "cloud_refine", enabled)
        for k in ("backend", "language", "cpu_threads"):
            if k in asr and asr[k] is not None:
                put("asr", k, asr[k])

        audio = patch.get("audio") or {}
        for k in ("output_dir", "sample_rate"):
            if k in audio and audio[k] is not None:
                put("audio", k, audio[k])

        dia = patch.get("diarization") or {}
        for flag in ("recognize_profiles", "community"):
            if flag in dia:
                if type(dia[flag]) is not bool:
                    raise ValueError("Invalid speaker option.")
                if flag == "community" and dia[flag]:
                    if not os.path.isfile(resolve_path("models/community-1/config.yaml")):
                        raise ValueError("Install Community-1 under models/community-1 before enabling it.")
                    try:
                        import pyannote.audio
                    except ImportError:
                        raise ValueError("Install pyannote.audio 4 first.") from None
                put("diarization", flag, dia[flag])
        for k in ("threshold", "diarize_mic", "num_speakers"):
            if k in dia and dia[k] is not None:
                put("diarization", k, dia[k])

        rt = patch.get("realtime") or {}
        if "backend" in rt:
            if rt["backend"] not in ("qwen3-asr-0.6b", "sensevoice", "whisper", "paraformer"):
                raise ValueError("Choose a valid realtime transcription engine.")
            put("realtime", "backend", rt["backend"])
        for k in ("enabled", "speaker_threshold", "max_segment_seconds", "min_silence_seconds"):
            if k in rt and rt[k] is not None:
                put("realtime", k, rt[k])

        spk = patch.get("speakers") or {}
        for k in ("mic_label", "remote_prefix"):
            if k in spk and spk[k] is not None:
                put("speakers", k, spk[k])

        if "hotwords" in patch and isinstance(patch["hotwords"], list):
            raw["hotwords"] = list(dict.fromkeys(str(w).strip() for w in patch["hotwords"] if str(w).strip()))
        if "replacements" in patch:
            if not isinstance(patch["replacements"], dict):
                raise ValueError("Invalid replacement dictionary.")
            for old, new in patch["replacements"].items():
                validate_replacement(old, new)
            raw["replacements"] = patch["replacements"]

        ui = patch.get("ui") or {}
        for k in ("subtitle", "font_size", "auto_summary"):
            if k in ui and ui[k] is not None:
                raw.setdefault("ui", {})[k] = ui[k]

        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        self.reload_cfg()
        if session_key:
            self.cfg["_transcription_session_key"] = session_key
        if self.session and not self.session.ended_at and llm:
            self.session.update_llm(self.cfg["llm"], llm.get("live_insights"))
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


def _session_dir(sid: str) -> str:
    d = safe_join(APP.out_root(), sid)
    if not os.path.isdir(d):
        raise FileNotFoundError(sid)
    return d


def _attachments_of(d: str, sid: str) -> list[dict]:
    adir = os.path.join(d, "attachments")
    if not os.path.isdir(adir):
        return []
    out = []
    for fn in sorted(os.listdir(adir)):
        full = os.path.join(adir, fn)
        if not os.path.isfile(full) or fn.startswith("."):
            continue
        out.append({
            "name": fn,
            "size": os.path.getsize(full),
            "url": f"/attachments/{urllib.parse.quote(sid)}/{urllib.parse.quote(fn)}",
        })
    return out


def _rewrite_transcript_md(d: str, utts: list[dict], sj: dict | None = None) -> None:
    sj = sj or _read_json(os.path.join(d, "session.json"), {}) or {}
    title = sj.get("title") or os.path.basename(d)
    started_at = sj.get("started_at", "")
    lines = ["# 会议文字稿", "", f"- 会议：{title}", f"- 时间：{started_at}", ""]
    for u in utts:
        lines.append(f"[{fmt_ts(u['start'])}] **{u['speaker']}**：{u['text']}")
    atomic(Path(d) / "transcript.md", "\n".join(lines) + "\n")


def replace_in_session(sid, old, new, remember, live):
    validate_replacement(old, new)
    with APP.lock:
        session = APP.session
        active = session is not None and not session.ended_at
        if live != (active and session.session_id == sid):
            raise ValueError("Meeting changed. Open the transcript and try again.")
        if APP.jobs.get(sid, {}).get("running"):
            raise ValueError("Wait for this transcript to finish processing.")
        if live:
            with session._lock:
                rows = list(session.utterances)
        else:
            directory = _session_dir(sid)
            path = Path(directory) / "transcript.json"
            doc = _read_json(path) if path.exists() else {"utterances": _utterances_of(directory)}
            if not doc or not isinstance(doc.get("utterances"), list):
                raise ValueError("Could not read the transcript.")
            rows = doc["utterances"]
        count = sum(row["text"].count(old) for row in rows)
        if not count:
            raise ValueError("No exact matches. Select text within a single speech segment.")
        if not live:
            for row in rows:
                row["text"] = row["text"].replace(old, new)
            atomic(path, json.dumps(doc, ensure_ascii=False, indent=2))
            _rewrite_transcript_md(directory, rows)
        saved = APP.cfg.get("replacements", {})
        if remember:
            saved = {**saved, old: new}
            APP.save_cfg({"replacements": saved})
        if live:
            session.update_replacements(saved, old, new, remember)
            return {"count": count, "state": session.snapshot()}
        if active and remember:
            session.update_replacements(saved)
        return {"count": count, "session": session_detail(sid)}


def session_meta(d: str) -> dict:
    name = os.path.basename(d)
    sj = _read_json(os.path.join(d, "session.json"), {}) or {}
    names = sj.get("speaker_names") or {}
    utts = _utterances_of(d)
    if names:
        for u in utts:
            u["speaker"] = names.get(u["speaker"], u["speaker"])
    struct = _read_json(os.path.join(d, "summary.json"))
    speakers = _speaker_stats(utts)
    tracks = sj.get("tracks", {}) or {}
    duration = 0.0
    for t in tracks.values():
        duration = max(duration, float(t.get("seconds", 0) or 0))
    if duration <= 0 and utts:
        duration = max(u["end"] for u in utts)
    devices = [t.get("device", "") for t in tracks.values() if t.get("device")]
    source = sj.get("source") or "Local recording"
    # 旧会议里存的是中文来源名，统一成英文显示
    source = {"本机录音": "Local recording", "本地导入": "Imported"}.get(source, source)
    if source == "Local recording" and any("Teams" in x for x in devices):
        source = "Microsoft Teams"
    attachments = _attachments_of(d, name)
    job = APP.jobs.get(name, {})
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
        "processing": bool(job.get("running")),
        "processing_error": bool(job.get("error")),
        "attachment_count": len(attachments),
        "language": sj.get("language") or APP.cfg.get("asr", {}).get("language", "auto"),
        "source": source,
        "devices": devices,
        "tags": sj.get("tags") or ["Meeting"],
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
    d = _session_dir(sid)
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
        "attachments": _attachments_of(d, sid),
        "markers": sj.get("markers", []),
        "speaker_names": names,
        "job": APP.jobs.get(sid),
        "pending_notes": _read_json(os.path.join(d, "notes-pending.json")),
    })
    return m


def list_trash() -> list[dict]:
    trash = os.path.join(APP.out_root(), ".trash")
    if not os.path.isdir(trash):
        return []
    items = []
    for name in sorted(os.listdir(trash), reverse=True):
        d = os.path.join(trash, name)
        if not os.path.isdir(d) or name.startswith("."):
            continue
        sj = _read_json(os.path.join(d, "session.json"), {}) or {}
        items.append({
            "id": name,
            "title": sj.get("title") or name,
            "started_at": sj.get("started_at") or "",
            "deleted_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(d))),
        })
    return items


def import_audio_session(title: str, filename: str, raw: bytes | BinaryIO, auto_process: bool = True,
                         *, size: int | None = None, transcript_ready=None) -> dict:
    if isinstance(raw, bytes):
        size = len(raw)
        if size > MAX_UPLOAD_BYTES:
            raise ValueError("Base64 imports are limited to 200 MiB.")
        raw = io.BytesIO(raw)
    if not size or size < 0:
        raise ValueError("Choose a non-empty audio file.")
    if size > MAX_AUDIO_BYTES:
        raise ValueError("Audio files can be up to 4 GiB.")
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in AUDIO_EXT:
        raise ValueError(f"Supported audio formats: {', '.join(AUDIO_EXT)}")
    base_title = (title or "").strip() or os.path.splitext(os.path.basename(filename))[0] or time.strftime("Imported audio %b %d, %H:%M")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = "".join(ch for ch in base_title if ch.isascii() and (ch.isalnum() or ch in "-_ "))[:40].strip().replace(" ", "_")
    sid = f"{stamp}_{safe}" if safe else f"{stamp}_import"
    sid, d = create_session_directory(APP.out_root(), sid)

    try:
        _save_import(d, filename, ext, base_title, raw, size)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise

    if auto_process:
        do_sum = bool(APP.cfg.get("ui", {}).get("auto_summary", True)) and LLMClient(APP.cfg).enabled
        reprocess(sid, do_summary=do_sum, do_correct=True, transcript_ready=transcript_ready)
    return session_detail(sid)


def _save_import(d, filename, ext, base_title, raw, size):
    import wave

    raw_path = os.path.join(d, "sys" + ext)
    with open(raw_path, "wb") as f:
        while size:
            block = raw.read(min(size, 1024**2))
            if not block:
                raise ValueError("Audio upload was incomplete.")
            f.write(block)
            size -= len(block)

    wav_path = os.path.join(d, "sys.wav")
    if ext != ".wav":
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("Non-WAV audio needs ffmpeg to convert. Convert the file to .wav or install ffmpeg.")
        try:
            subprocess.run(
                [ffmpeg, "-nostdin", "-y", "-i", raw_path, "-vn", "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", wav_path],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise RuntimeError("Audio conversion failed. Check the file and ffmpeg installation.") from e

    try:
        with wave.open(wav_path, "rb") as wf:
            sr = wf.getframerate()
            frames = wf.getnframes()
            if wf.getsampwidth() != 2:
                raise ValueError("WAV imports require 16-bit PCM audio.")
            if not frames or not sr:
                raise ValueError("The file contains no audio.")
            # The WAV header can claim more frames than the uploaded file contains.
            wf.setpos(frames - 1)
            if len(wf.readframes(1)) != wf.getnchannels() * 2:
                raise ValueError("Incomplete WAV file.")
            seconds = round(frames / sr, 3)
    except (wave.Error, EOFError, RuntimeError) as e:
        raise ValueError("Invalid WAV file.") from e

    sj = {
        "session_dir": d,
        "title": base_title,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ended_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "final": True,
        "source": "Imported",
        "tags": ["Meeting", "Imported"],
        "tracks": {
            "sys": {
                "file": "sys.wav",
                "device": os.path.basename(filename),
                "sample_rate": sr,
                "frames": frames,
                "seconds": seconds,
                "gaps": [],
                "pauses": [],
                "dropped_blocks": 0,
                "error": None,
            }
        },
    }
    with open(os.path.join(d, "session.json"), "w", encoding="utf-8") as f:
        json.dump(sj, f, ensure_ascii=False, indent=2)


# ------------------------------------------------------------------ 后台任务

def start_job(sid: str, fn):
    with APP.lock:
        if APP.session and APP.session.session_id == sid and not APP.session.ended_at:
            raise ValueError("Finish this recording before processing it.")
        if APP.jobs.get(sid, {}).get("running"):
            raise ValueError("This meeting is already processing.")
        APP.jobs[sid] = {"running": True, "progress": "Preparing…", "done": False, "error": None}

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


def reprocess(sid: str, do_summary: bool = True, do_correct: bool = True, *, transcript_ready=None):
    d = _session_dir(sid)

    def work(say):
        from transcribe import process_session
        from insights import structured_summary
        cfg = APP.cfg
        res = process_session(cfg, d, do_summary=False, do_correct=do_correct, progress=say)
        APP.jobs[sid]["warning"] = res.get("refine_warning", "")
        utts = res["utterances"]
        sj = _read_json(os.path.join(d, "session.json"), {}) or {}
        names = sj.get("speaker_names") or {}
        for u in utts:
            u["speaker"] = names.get(u["speaker"], u["speaker"])
        meta = {"title": sj.get("title") or sid, "started_at": sj.get("started_at", ""),
                "duration": res["meta"].get("duration", 0)}
        atomic(Path(d) / "transcript.json", json.dumps(
            {"meta": meta, "hotwords": res.get("hotwords", []), "utterances": utts},
            ensure_ascii=False, indent=2))
        if transcript_ready:
            transcript_ready(d, meta["title"])
        _rewrite_transcript_md(d, utts, sj)

        if do_summary:
            client = LLMClient(cfg)
            if not client.enabled:
                raise RuntimeError("No AI model configured (Settings → AI model).")
            llm = cfg.get("llm", {})
            struct = structured_summary(
                client, utts, directory=d,
                detail=llm.get("detail", "standard"),
                language=llm.get("output_language", "auto"),
                custom_prompt=llm.get("custom_prompt", ""),
                auto_actions=bool(llm.get("auto_actions", True)),
                auto_issues=bool(llm.get("auto_issues", True)),
                progress=say,
            )
            save_notes(d, struct, meta)

    start_job(sid, work)


def regenerate_summary(sid: str):
    d = _session_dir(sid)
    utts = _utterances_of(d)
    if not utts:
        raise RuntimeError("This meeting has no transcript yet. Transcribe it first.")

    def work(say):
        from insights import structured_summary
        cfg = APP.cfg
        client = LLMClient(cfg)
        if not client.enabled:
            raise RuntimeError("No AI model configured (Settings → AI model).")
        llm = cfg.get("llm", {})
        sj = _read_json(os.path.join(d, "session.json"), {}) or {}
        names = sj.get("speaker_names") or {}
        if names:
            for u in utts:
                u["speaker"] = names.get(u["speaker"], u["speaker"])
        struct = structured_summary(
            client, utts, directory=d,
            detail=llm.get("detail", "standard"),
            language=llm.get("output_language", "auto"),
            custom_prompt=llm.get("custom_prompt", ""),
            auto_actions=bool(llm.get("auto_actions", True)),
            auto_issues=bool(llm.get("auto_issues", True)),
            progress=say,
        )
        meta = {"title": sj.get("title") or sid, "started_at": sj.get("started_at", ""),
                "duration": max((u["end"] for u in utts), default=0)}
        save_notes(d, struct, meta)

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
            if path.startswith("/attachments/"):
                return self._attachment(path)
            return self._static(path)
        except FileNotFoundError as e:
            self._err(f"Not found: {e}", 404)
        except ValueError as e:
            self._err(e, 400)
        except Exception as e:
            LOG.error("GET %s 出错：%s\n%s", self.path, e, traceback.format_exc())
            self._err(e, 500)

    def do_POST(self):
        try:
            ensure_com()
            u = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(u.path)
            if path == "/api/sessions/import":
                size = int(self.headers.get("Content-Length") or 0)
                stream = self.headers.get_content_type() == "application/octet-stream"
                if size <= 0 or size > (MAX_AUDIO_BYTES if stream else MAX_UPLOAD_BYTES * 4 // 3 + 65536):
                    self.close_connection = True
                    if size <= 0:
                        return self._err("Choose a non-empty audio file.")
                    return self._err("Audio files can be up to 4 GiB." if stream else
                                     "Base64 imports are limited to 200 MiB.", 413)
                if stream:
                    args = urllib.parse.parse_qs(u.query)
                    try:
                        det = import_audio_session(args.get("title", [""])[0], args.get("filename", [""])[0],
                                                   self.rfile, auto_process=args.get("process", ["1"])[0] != "0",
                                                   size=size, transcript_ready=getattr(self.server, "transcript_ready", None))
                    except (ValueError, RuntimeError) as e:
                        self.close_connection = True
                        return self._err(e)
                    return self._json({"ok": True, "session": det})
            if path.startswith("/api/voices/"):
                host = self.headers.get("Host", "")
                if host not in (f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}") or self.headers.get("Origin") != "http://" + host:
                    return self._err("Local requests only.", 403)
                if self.headers.get_content_type() != "application/json" or int(self.headers.get("Content-Length", 0)) > 12*1024**2:
                    return self._err("Use a WAV sample under 8 MB.", 413)
                payload = self._body()
                if path == "/api/voices/preview":
                    sid, label = payload["id"], payload["label"]
                    if not label or label.endswith("?"):
                        return self._err("Unassigned speech may contain multiple speakers.")
                    if payload.get("live"):
                        session = APP.session
                        if not session or session.session_id != sid:
                            return self._err("This meeting has ended. Open it in Meetings.")
                        with session._lock:
                            clips = list(session.clips.get(label, []))
                    else:
                        directory = _session_dir(sid)
                        turns = _utterances_of(directory)
                        names = _read_json(os.path.join(directory, "session.json"), {}).get("speaker_names", {})
                        for turn in turns:
                            turn["speaker"] = names.get(turn["speaker"], turn["speaker"])
                        clips = voices.recorded_clips(directory, turns, label)
                    raw, enabled, suggestion = voices.preview(APP.cfg, clips, int(payload.get("offset", 0)))
                    return self._json({"audio": base64.b64encode(raw).decode(), "enabled": enabled,
                                       "suggestion": suggestion, "multiple": len(clips) > 1,
                                       "enough": len(raw) >= 160000 + 44})
                if path == "/api/voices/enroll":
                    with APP.lock:
                        enabled = APP.cfg["diarization"].get("recognize_profiles")
                        if payload.get("consent") is not True or (not enabled and payload.get("enable_identification") is not True):
                            return self._err("Enable identification and confirm permission first.", 403)
                        voices.enroll(APP.cfg, payload.get("name", ""), base64.b64decode(payload.get("audio", ""), validate=True))
                        if not enabled:
                            # Invalid or mixed samples must never turn on identification.
                            try:
                                APP.save_cfg({"diarization": {"recognize_profiles": True}})
                            except OSError:
                                return self._err("Voiceprint saved. Enable identification in Settings → Speakers.", 500)
                elif path == "/api/voices/delete":
                    voices.remove(payload.get("id"))
                elif path != "/api/voices/list":
                    return self._err("Not found", 404)
                return self._json({"profiles": voices.profiles()})
            if path == "/api/hotwords/preview":
                size = int(self.headers.get("Content-Length") or 0)
                if self.headers.get_content_type() != "application/octet-stream" or not 0 < size <= 1024**2:
                    self.close_connection = True
                    return self._err("Choose a non-empty CSV file up to 1 MB.")
                data = self.rfile.read(size)
                if len(data) != size:
                    return self._err("Incomplete CSV upload.")
                return self._json({"hotwords": parse_hotwords(data)})
            if path == "/api/wiki/materials/upload":
                filename = urllib.parse.parse_qs(u.query).get("filename", [""])[0]
                if not filename.lower().endswith((".md", ".markdown", ".txt")) or any(c in filename for c in ("/", "\\", "\x00", "\r", "\n")):
                    return self._err("Choose a Markdown or TXT file.")
                if self.headers.get_content_type() != "application/octet-stream":
                    return self._err("Upload the file as application/octet-stream.", 415)
                size = int(self.headers.get("Content-Length") or 0)
                if size > 2 * 1024**2:
                    return self._err("Each file can be up to 2 MB.", 413)
                if size <= 0:
                    return self._err("The file is empty.")
                raw = self.rfile.read(size)
                if len(raw) != size:
                    return self._err("The upload was incomplete.")
                try:
                    content = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    return self._err("Upload a UTF-8 encoded text file.")
                return self._api_post("/api/wiki/materials", {"title": filename, "text": content})
            body = self._body()
            if path.startswith("/api/"):
                self._trace(f"POST {path}")
                if path.startswith("/api/session/") and path != "/api/session/references":
                    # Serialize recorder controls, never the background processing itself.
                    with APP.lock:
                        if self.server.quit_requested.is_set():
                            return self._err("Meeting Copilot is shutting down.", 409)
                        session = APP.session
                        if body.get("session_id") and (not session or session.session_id != body["session_id"]):
                            return self._err("The meeting has changed. Please refresh.", 409)
                        if session and session.ended_at and path not in ("/api/session/start", "/api/session/new"):
                            return self._err("This meeting has ended.", 409)
                        return self._api_post(path, body)
                return self._api_post(path, body)
            self._err("not found", 404)
        except FileNotFoundError as e:
            self._err(f"Not found: {e}", 404)
        except ValueError as e:
            self._err(e, 400)
        except Exception as e:
            self._trace(f"POST {self.path} 出错：{e}")
            LOG.error("POST %s 出错：%s\n%s", self.path, e, traceback.format_exc())
            self._err(e, 500)

    # ---- 静态
    def _static(self, path):
        rel = path.lstrip("/") or "index.html"
        if rel.startswith("web/"):
            rel = rel[4:]
        try:
            full = safe_join(WEB_DIR, rel)
        except ValueError:
            return self._err("not found", 404)
        if not os.path.isfile(full):
            return self._err("not found", 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith(("text/", "application/javascript", "application/json")):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            data = f.read()
        self._send(200, data, ctype)

    # ---- 附件下载
    def _attachment(self, path):
        parts = path.split("/")
        if len(parts) < 4:
            return self._err("bad path", 400)
        sid, fn = parts[2], "/".join(parts[3:])
        try:
            adir = safe_join(_session_dir(sid), "attachments")
            full = safe_join(adir, fn)
        except (ValueError, FileNotFoundError):
            return self._err("not found", 404)
        if not os.path.isfile(full):
            return self._err("not found", 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            data = f.read()
        qname = urllib.parse.quote(os.path.basename(full))
        self._send(200, data, ctype, {
            "Content-Disposition": f'inline; filename="{qname}"; filename*=UTF-8\'\'{qname}'
        })

    # ---- 音频（支持 Range，浏览器才能拖进度）
    def _media(self, path):
        parts = path.split("/")
        if len(parts) < 4:
            return self._err("bad path", 400)
        sid, fn = parts[2], parts[3]
        try:
            full = safe_join(APP.out_root(), sid, fn)
        except ValueError:
            return self._err("not found", 404)
        if not os.path.isfile(full):
            return self._err("not found", 404)
        size = os.path.getsize(full)
        ctype = mimetypes.guess_type(full)[0] or "audio/wav"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", rng)
            if not match or not any(match.groups()):
                return self._err("range", 416)
            if match[1]:
                start = int(match[1])
                if match[2]:
                    end = min(end, int(match[2]))
            else:
                start = max(0, size - int(match[2]))
            if start > end:
                return self._err("range", 416)
        remaining = end - start + 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(remaining))
        self.end_headers()
        try:
            with open(full, "rb") as f:
                f.seek(start)
                while remaining:
                    block = f.read(min(remaining, 1024**2))
                    if not block:
                        self.close_connection = True
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # ---- GET API
    def _api_get(self, path, qs):
        if path == "/api/wiki/material":
            return self._json({"ok": True, "material": self.server.wiki().material((qs.get("id") or [""])[0])})
        if path == "/api/wiki/materials":
            wiki = self.server.wiki()
            materials = []
            for sid in wiki.materials():
                doc = wiki.material(sid)
                materials.append({"id": sid, "title": doc["title"], "kind": doc["kind"], "created_at": doc["created_at"]})
            return self._json({"ok": True, "materials": sorted(materials, key=lambda d: d["created_at"], reverse=True),
                               "directory": str(wiki.store / "materials")})
        if path == "/api/wiki/sources":
            wiki = self.server.wiki()
            policy = wiki.policy
            excluded = set(policy["excluded"])
            available = wiki.sources(all_meetings=True)
            materials = wiki.materials()
            return self._json({"ok": True, "meetings": [
                {"id": sid, "title": (wiki.material(sid)["title"] if sid in materials else
                 (_read_json(wiki.root / sid / "session.json", {}) or {}).get("title") or sid),
                 "project": policy.get("projects", {}).get(sid, ""),
                 "detected_project": wiki.detected_projects.get(sid, ""),
                 "included": sid not in excluded, "stamp": slug(json.dumps(available[sid]))}
                for sid in sorted(available, reverse=True)]})
        if path == "/api/wiki":
            return self._json({"ok": True, **self.server.wiki().status(APP.cfg)})

        if path == "/api/bootstrap":
            from voice_record import list_devices, pick_default
            loopbacks, mics = list_devices()
            session = APP.session
            llm = APP.cfg.get("llm", {})
            asr = APP.cfg.get("asr", {})
            rt = APP.cfg.get("realtime", {})
            ui = APP.cfg.get("ui", {"subtitle": True, "font_size": 15, "auto_summary": True})
            return self._json({
                "ok": True,
                "platform": sys.platform,
                "devices": {
                    "loopbacks": [{"id": d["id"], "name": d["name"]} for d in loopbacks],
                    "mics": [{"id": d["id"], "name": d["name"]} for d in mics],
                    "default_sys": (pick_default(loopbacks, "speaker") or {}).get("id"),
                    "default_mic": (pick_default(mics, "microphone") or {}).get("id"),
                },
                "llm": {"enabled": llm_ready(llm),
                        "model": llm.get("model", ""), "base_url": llm.get("base_url", ""),
                        "live_insights": bool(llm.get("live_insights", True))},
                "asr": {"backend": asr.get("backend", "sensevoice"), "language": asr.get("language", "auto")},
                "realtime": {"backend": realtime_backend(APP.cfg), "enabled": bool(rt.get("enabled", True))},
                "ui": {"subtitle": ui.get("subtitle", True) is not False,
                       "font_size": ui.get("font_size", 15),
                       "auto_summary": ui.get("auto_summary", True) is not False},
                "models": check_models_status(APP.cfg),
                "state": session.snapshot() if session else None,
                "sessions": list_sessions(),
                "trash_count": len(list_trash()),
                "output_dir": APP.out_root(),
            })

        if path == "/api/models/status":
            return self._json({"ok": True, "models": check_models_status(APP.cfg)})

        if path == "/api/trash":
            return self._json({"ok": True, "items": list_trash()})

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
            session = APP.session
            processing = {sid: job["progress"] for sid, job in APP.jobs.copy().items() if job["running"]}
            return self._json({"ok": True, "state": session.snapshot(since) if session else None,
                               "processing": processing, "wiki_activity": self.server.wiki_activity()})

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
            d = _session_dir(sid)
            if fmt == "json":
                data = json.dumps(session_detail(sid), ensure_ascii=False, indent=2).encode("utf-8")
                name, ctype = f"{sid}.json", "application/json; charset=utf-8"
            elif fmt == "txt":
                det = session_detail(sid)
                utts = det.get("utterances") or []
                text = "\n".join(f"[{fmt_ts(u['start'])}] {u['speaker']}：{u['text']}" for u in utts)
                data, name, ctype = text.encode("utf-8"), f"{sid}-transcript.txt", "text/plain; charset=utf-8"
            elif fmt == "slides":
                from insights import struct_to_slides_html
                det = session_detail(sid)
                struct = det.get("summary") or {}
                data = struct_to_slides_html(struct, det).encode("utf-8")
                name, ctype = f"{sid}-slides.html", "text/html; charset=utf-8"
            else:
                p = os.path.join(d, "summary.md")
                data = b""
                if os.path.isfile(p):
                    with open(p, "rb") as f:
                        data = f.read()
                if not data.strip():
                    struct = _read_json(os.path.join(d, "summary.json"), {}) or {}
                    if not any(struct.get(k) for k in ("overview", "topics", "actions", "decisions", "risks", "participants", "raw_text")):
                        return self._err("Generate meeting notes before exporting.", 409)
                    from insights import struct_to_markdown
                    data = struct_to_markdown(struct, session_meta(d)).encode("utf-8")
                name, ctype = f"{sid}-notes.md", "text/markdown; charset=utf-8"
            qname = urllib.parse.quote(name)
            return self._send(200, data, ctype,
                              {"Content-Disposition": f'attachment; filename="{qname}"; filename*=UTF-8\'\'{qname}'})

        if path == "/api/settings":
            return self._json({"ok": True, "settings": self._settings_payload()})

        if path == "/api/llm/models":
            return self._json(self._llm_models())

        self._err("not found", 404)

    def _settings_payload(self) -> dict:
        cfg = APP.cfg
        llm = cfg.get("llm", {})
        key = llm.get("api_key", "") or ""
        masked = "***" if key else ""
        models_dir = resolve_path("models")
        size = 0
        for root, _dirs, files in os.walk(models_dir):
            for fn in files:
                try:
                    size += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
        return {
            "llm": {"note_chars": llm.get("note_chars", 3200), "provider": llm.get("provider", "custom"), "providers": public_catalog(llm),
                    "base_url": llm.get("base_url", ""), "api_key_masked": masked,
                    "has_key": bool(key), "enabled": llm_ready(llm), "model": llm.get("model", ""),
                    "proxy": "" if "@" in (llm.get("proxy") or "") else llm.get("proxy", ""), "detail": llm.get("detail", "standard"),
                    "output_language": llm.get("output_language", "auto"),
                    "custom_prompt": llm.get("custom_prompt", ""),
                    "correct_terms": bool(llm.get("correct_terms", True)),
                        "live_insights": bool(llm.get("live_insights", True)),
                    "auto_actions": bool(llm.get("auto_actions", True)),
                    "auto_issues": bool(llm.get("auto_issues", True)),
                    "temperature": llm.get("temperature", 0.2)},
            "asr": {"backend": cfg.get("asr", {}).get("backend", "sensevoice"),
                    "cloud_refine": cfg.get("asr", {}).get("cloud_refine", False),
                    "has_transcription_key": bool(transcription_key(cfg)),
                    "language": cfg.get("asr", {}).get("language", "auto"),
                    "cpu_threads": cfg.get("asr", {}).get("cpu_threads", 12)},
            "audio": {"output_dir": cfg.get("audio", {}).get("output_dir", "recordings"),
                      "sample_rate": cfg.get("audio", {}).get("sample_rate", 48000)},
            "diarization": {"recognize_profiles": cfg["diarization"].get("recognize_profiles", False),
                            "community": cfg["diarization"].get("community", False),
                            "embedding": os.path.basename(cfg["diarization"].get("embedding_model", "")),
                            "vad": os.path.isfile(resolve_path(voices.SILERO)),
                            "threshold": cfg.get("diarization", {}).get("threshold", 0.5),
                            "diarize_mic": bool(cfg.get("diarization", {}).get("diarize_mic", False)),
                            "num_speakers": cfg.get("diarization", {}).get("num_speakers", -1)},
            "realtime": {"backend": realtime_backend(cfg), "enabled": bool(cfg.get("realtime", {}).get("enabled", True)),
                         "speaker_threshold": cfg.get("realtime", {}).get("speaker_threshold", 0.55),
                         "max_segment_seconds": cfg.get("realtime", {}).get("max_segment_seconds", 12),
                         "min_silence_seconds": cfg.get("realtime", {}).get("min_silence_seconds", 0.6)},
            "speakers": {"mic_label": cfg.get("speakers", {}).get("mic_label", "Me"),
                         "remote_prefix": cfg.get("speakers", {}).get("remote_prefix", "Speaker ")},
            "hotwords": cfg.get("hotwords", []),
            "replacements": cfg.get("replacements", {}),
            "ui": cfg.get("ui", {"subtitle": True, "font_size": 15, "auto_summary": True}),
            "info": {"models_size_gb": round(size / (1024 ** 3), 2),
                     "models": check_models_status(cfg),
                     "platform": sys.platform,
                     "output_dir_abs": APP.out_root(),
                     "python": sys.version.split()[0],
                     "session_count": len(list_sessions()),
                     "trash_count": len(list_trash())},
        }

    def _draft_llm(self, body):
        if "provider" not in body:
            return APP.cfg.get("llm", {})
        with open(ensure_config_file(), encoding="utf-8") as f:
            llm = json.load(f).get("llm", {})
        select_connection(llm, body)
        apply_environment(llm)
        return llm

    def _llm_models(self, llm=None) -> dict:
        import urllib.request
        llm = APP.cfg.get("llm", {}) if llm is None else llm
        base = (llm.get("base_url") or "").rstrip("/")
        if not base:
            return {"ok": False, "error": "No gateway URL configured"}
        client = LLMClient({"llm": llm})
        try:
            req = urllib.request.Request(base + "/models", headers=client.auth_headers())
            with client.opener.open(req, timeout=25) as r:
                body = json.loads(r.read().decode("utf-8"))
            ids = [m.get("id") for m in body.get("data", []) if m.get("id")]
            return {"ok": True, "models": ids}
        except Exception as e:
            return {"ok": False, "error": model_error_message(e)}

    # ---- POST API
    def _api_post(self, path, body):
        if path == "/api/wiki/materials":
            wiki = self.server.wiki()
            sid = wiki.import_material(body.get("title"), body.get("text"), body.get("kind", "资料"))
            wiki.queue(sid, body["title"])
            self.server.wiki_wakeup.set()
            return self._json({"ok": True, "id": sid})
        if path == "/api/wiki/mode":
            wiki = self.server.wiki()
            wiki.set_mode(body.get("mode"), body.get("excluded"), body.get("projects"))
            self.server.wiki_wakeup.set()
            return self._json({"ok": True, **wiki.status(APP.cfg)})
        if path == "/api/session/references":
            session = APP.session
            if not session or body.get("session_id") != session.session_id or session.ended_at:
                return self._err("The meeting has ended or changed.")
            wiki = self.server.wiki()
            policy = wiki.policy
            scope = wiki.scope_id(policy)
            with session._lock:
                recent = [u["text"] for u in session.utterances[-120:]]
                count = len(session.utterances)
                insights = dict(session.insights)
                cfg = session.cfg
                title = session.title
            if insights.get("question_scope", scope) != scope:
                insights = {}
            client = None
            if policy["mode"] == "learn" and llm_ready(cfg.get("llm") or {}):
                client = LLMClient(cfg)
                client.timeout = min(20, client.timeout)

            def current():
                return (APP.session is session and not session.ended_at and cfg is session.cfg
                        and self.server.wiki() is wiki and wiki.policy == policy)

            answer = wiki.live_answer(recent, session.session_id, title=title,
                                      project=body.get("project", ""), detected=insights.get("knowledge_project", ""),
                                      summary=insights.get("knowledge_question", ""),
                                      newer=count - insights.get("question_count", 0), client=client, current=current)
            # A slow verification must not publish after a change of scope or source.
            with session._lock:
                latest = [u["text"] for u in session.utterances[count:]]
            if latest and resolve_project(latest, "", wiki.project_names) not in ("", answer["project"]):
                answer.update(status="waiting", hits=[], question="")
            if answer["hits"] and not wiki.current_evidence(answer["hits"]):
                answer.update(status="unverified", hits=[])
            if not current():
                return self._err("Meeting or knowledge settings changed. Refresh to try again.")
            return self._json({**answer, "count": count, "scope": scope})

        if path == "/api/wiki/search":
            hits = self.server.wiki().search(str(body.get("query") or ""), str(body.get("kind") or ""), limit=50)
            return self._json({"ok": True, "hits": hits})

        if path == "/api/session/start":
            if APP.session is not None and APP.session.ended_at is None:
                return self._err("A meeting is already in progress.")
            # 录音前把电平探针全部停掉：同一个设备被两个流同时打开会出问题
            with APP.probe_lock:
                if not APP.stop_probes():
                    return self._err("Audio input is still closing. Try again in a moment.", 409)
            title = body.get("title") or ""
            topic = body.get("review_topic", "")
            if not isinstance(topic, str) or len(topic) > 200:
                return self._err("Topic can be up to 200 characters.")
            s = LiveSession(
                APP.cfg, title=title,
                sys_id=body.get("sys_id"), mic_id=body.get("mic_id"),
                out_root=APP.out_root(),
                realtime_enabled=bool(body.get("realtime", True)),
                live_insights_enabled=bool(body.get("live_insights", True)))
            s.review_topic = topic.strip()
            s.wiki = self.server.wiki()
            s.transcript_ready = self.server.transcript_ready
            try:
                s.start()
            except Exception as e:
                LOG.error("开始录音失败：%s", e)
                return self._err(f"Couldn't start recording: {e}")
            APP.session = s
            return self._json({"ok": True, "state": s.snapshot()})

        if path == "/api/session/pause":
            if APP.session is None:
                return self._err("No meeting in progress.")
            APP.session.set_pause(bool(body.get("paused", True)))
            return self._json({"ok": True, "state": APP.session.snapshot()})

        if path == "/api/session/mic-mute":
            if APP.session is None:
                return self._err("No meeting in progress.")
            APP.session.set_mic_muted(bool(body.get("muted", True)))
            return self._json({"ok": True, "state": APP.session.snapshot()})

        if path == "/api/session/insights/refresh":
            if APP.session is None:
                return self._err("No meeting in progress.")
            topic = body.get("topic")
            if topic is not None and (not isinstance(topic, str) or len(topic) > 200):
                return self._err("Topic can be up to 200 characters.")
            started = APP.session.refresh_insights(topic.strip() if topic is not None else None)
            return self._json({"ok": True, "started": started, "state": APP.session.snapshot()})

        if path == "/api/session/mark":
            if APP.session is None:
                return self._err("No meeting in progress.")
            m = APP.session.mark(body.get("label") or "Highlight")
            return self._json({"ok": True, "marker": m})

        if path == "/api/session/speaker/rename":
            if APP.session is None:
                return self._err("No meeting in progress.")
            APP.session.rename_speaker(body.get("label", ""), body.get("name", ""))
            return self._json({"ok": True, "state": APP.session.snapshot()})

        if path == "/api/session/speaker/merge":
            if APP.session is None:
                return self._err("No meeting in progress.")
            APP.session.merge_speakers(body.get("src", ""), body.get("dst", ""))
            return self._json({"ok": True, "state": APP.session.snapshot()})

        if path == "/api/session/stop":
            if APP.session is None or APP.session.ended_at:
                return self._err("No meeting in progress.", 409)
            d = APP.session.stop()
            # The worker owns this status even after a new recording replaces APP.session.
            APP.jobs[APP.session.session_id] = APP.session.post
            APP.last_session_dir = d
            return self._json({"ok": True, "dir": d, "state": APP.session.snapshot()})

        if path == "/api/session/new":
            if APP.session and not APP.session.ended_at:
                return self._err("Finish the current meeting first.", 409)
            APP.session = None
            return self._json({"ok": True})

        # ---- 历史会话
        if path == "/api/sessions/import":
            fn = (body.get("filename") or "").strip()
            b64 = body.get("content_base64") or ""
            if not fn or not b64:
                return self._err("Choose an audio file first.")
            try:
                raw = base64.b64decode(b64)
            except Exception:
                return self._err("The audio file encoding is invalid.")
            try:
                det = import_audio_session(
                    body.get("title") or "", fn, raw,
                    auto_process=bool(body.get("process", True)),
                    transcript_ready=getattr(self.server, "transcript_ready", None),
                )
            except (ValueError, RuntimeError) as e:
                return self._err(str(e))
            return self._json({"ok": True, "session": det})

        m = re.match(r"^/api/sessions/([^/]+)/replace$", path)
        if m:
            result = replace_in_session(m.group(1), body.get("old"), body.get("new"),
                                        body.get("remember") is True, body.get("live") is True)
            if "session" in result:
                session = result["session"]
                self.server.transcript_ready(session["dir"], session["title"])
            return self._json({"ok": True, **result})

        m = re.match(r"^/api/sessions/([^/]+)/process$", path)
        if m:
            reprocess(m.group(1), do_summary=bool(body.get("summary", True)),
                      do_correct=bool(body.get("correct", True)), transcript_ready=self.server.transcript_ready)
            return self._json({"ok": True})

        m = re.match(r"^/api/sessions/([^/]+)/regenerate$", path)
        if m:
            regenerate_summary(m.group(1))
            return self._json({"ok": True})

        m = re.match(r"^/api/sessions/([^/]+)/open-folder$", path)
        if m:
            d = _session_dir(m.group(1))
            open_path_in_os(d)
            return self._json({"ok": True})

        m = re.match(r"^/api/sessions/([^/]+)/rename$", path)
        if m:
            sid = m.group(1)
            d = _session_dir(sid)
            p = os.path.join(d, "session.json")
            sj = _read_json(p, {}) or {}
            sj["title"] = (body.get("title") or "").strip() or sj.get("title") or sid
            atomic(Path(p), json.dumps(sj, ensure_ascii=False, indent=2))
            if (Path(d) / "transcript.json").is_file():
                self.server.transcript_ready(d, sj["title"])
            return self._json({"ok": True, "title": sj["title"]})

        m = re.match(r"^/api/sessions/([^/]+)/speaker/rename$", path)
        if m:
            sid = m.group(1)
            d = _session_dir(sid)
            p = os.path.join(d, "session.json")
            sj = _read_json(p, {}) or {}
            names = sj.setdefault("speaker_names", {})
            label, name = body.get("label", ""), (body.get("name") or "").strip()
            if not label or not name:
                return self._err("Missing parameters.")
            # 更新已有映射：若此前已有旧标签映射到 label，一并改到 name
            for k, v in list(names.items()):
                if v == label:
                    names[k] = name
            names[label] = name
            atomic(Path(p), json.dumps(sj, ensure_ascii=False, indent=2))
            # 同步改写 transcript.json 和 transcript.md 里的显示名
            tp = os.path.join(d, "transcript.json")
            tj = _read_json(tp)
            if tj and isinstance(tj.get("utterances"), list):
                for u in tj["utterances"]:
                    if u.get("speaker") == label:
                        u["speaker"] = name
                atomic(Path(tp), json.dumps(tj, ensure_ascii=False, indent=2))
                _rewrite_transcript_md(d, tj["utterances"], sj)
                self.server.transcript_ready(d, sj.get("title") or sid)
            return self._json({"ok": True, "session": session_detail(sid)})

        m = re.match(r"^/api/sessions/([^/]+)/speaker/merge$", path)
        if m:
            sid = m.group(1)
            d = _session_dir(sid)
            src, dst = (body.get("src") or "").strip(), (body.get("dst") or "").strip()
            if not src or not dst or src == dst:
                return self._err("Missing parameters.")
            p = os.path.join(d, "session.json")
            sj = _read_json(p, {}) or {}
            names = sj.setdefault("speaker_names", {})
            for k, v in list(names.items()):
                if v == src:
                    names[k] = dst
            names[src] = dst
            atomic(Path(p), json.dumps(sj, ensure_ascii=False, indent=2))
            tp = os.path.join(d, "transcript.json")
            tj = _read_json(tp)
            if tj and isinstance(tj.get("utterances"), list):
                for u in tj["utterances"]:
                    if u.get("speaker") == src:
                        u["speaker"] = dst
                atomic(Path(tp), json.dumps(tj, ensure_ascii=False, indent=2))
                _rewrite_transcript_md(d, tj["utterances"], sj)
                self.server.transcript_ready(d, sj.get("title") or sid)
            return self._json({"ok": True, "session": session_detail(sid)})

        m = re.match(r"^/api/sessions/([^/]+)/attachments$", path)
        if m:
            sid = m.group(1)
            d = _session_dir(sid)
            fn = os.path.basename((body.get("name") or "").strip())
            b64 = body.get("content_base64") or ""
            if not fn or fn.startswith(".") or not b64:
                return self._err("Invalid attachment parameters.")
            try:
                raw = base64.b64decode(b64)
            except Exception:
                return self._err("The attachment encoding is invalid.")
            if len(raw) > MAX_ATTACH_BYTES:
                return self._err(f"Attachment is too large (max {MAX_ATTACH_BYTES // (1024 * 1024)} MB).")
            adir = os.path.join(d, "attachments")
            os.makedirs(adir, exist_ok=True)
            dst = safe_join(adir, fn)
            with open(dst, "wb") as f:
                f.write(raw)
            return self._json({"ok": True, "session": session_detail(sid)})

        m = re.match(r"^/api/sessions/([^/]+)/attachments/delete$", path)
        if m:
            sid = m.group(1)
            d = _session_dir(sid)
            fn = os.path.basename((body.get("name") or "").strip())
            if not fn:
                return self._err("Invalid file name.")
            adir = os.path.join(d, "attachments")
            full = safe_join(adir, fn)
            if os.path.isfile(full):
                os.remove(full)
            return self._json({"ok": True, "session": session_detail(sid)})

        m = re.match(r"^/api/sessions/([^/]+)/summary/edit$", path)
        if m:
            sid = m.group(1)
            d = _session_dir(sid)
            struct = body.get("summary")
            if not isinstance(struct, dict):
                return self._err("Invalid format.")
            from insights import struct_to_markdown
            with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as f:
                json.dump(struct, f, ensure_ascii=False, indent=2)
            with open(os.path.join(d, "summary.md"), "w", encoding="utf-8") as f:
                f.write(struct_to_markdown(struct, session_meta(d)))
            return self._json({"ok": True, "session": session_detail(sid)})

        m = re.match(r"^/api/sessions/([^/]+)/delete$", path)
        if m:
            sid = m.group(1)
            with APP.lock:
                try:
                    d = _session_dir(sid)
                except (FileNotFoundError, ValueError):
                    return self._err("Meeting not found.", 404)
                if (APP.jobs.get(sid, {}).get("running") or
                        (APP.session and APP.session.session_id == sid and not APP.session.ended_at)):
                    return self._err("Wait for recording and processing to finish before deleting.", 409)
                trash = os.path.join(APP.out_root(), ".trash")
                os.makedirs(trash, exist_ok=True)
                dst = os.path.join(trash, f"{sid}-{time.strftime('%H%M%S')}")
                shutil.move(d, dst)
            self.server.wiki_wakeup.set()
            return self._json({"ok": True, "moved_to": dst})

        # ---- 回收站
        if path == "/api/trash/empty":
            trash = os.path.join(APP.out_root(), ".trash")
            if os.path.isdir(trash):
                names = os.listdir(trash)
                self.server.wiki().forget_trashed(names)
                for name in names:
                    full = os.path.join(trash, name)
                    if os.path.isdir(full):
                        shutil.rmtree(full)
                    elif os.path.isfile(full):
                        os.remove(full)
                self.server.wiki_wakeup.set()
            return self._json({"ok": True})

        m = re.match(r"^/api/trash/([^/]+)/restore$", path)
        if m:
            tid = m.group(1)
            trash = os.path.join(APP.out_root(), ".trash")
            try:
                src = safe_join(trash, tid)
            except ValueError:
                return self._err("Invalid path.", 400)
            if not os.path.isdir(src):
                return self._err("This item is not in the trash.", 404)
            # 去掉删除时附加的 -HHMMSS 后缀
            base_id = re.sub(r"-\d{6}$", "", tid) or tid
            dst = safe_join(APP.out_root(), base_id)
            if os.path.exists(dst):
                dst = safe_join(APP.out_root(), f"{base_id}_restored_{time.strftime('%H%M%S')}")
            shutil.move(src, dst)
            self.server.wiki_wakeup.set()
            return self._json({"ok": True, "id": os.path.basename(dst)})

        m = re.match(r"^/api/trash/([^/]+)/purge$", path)
        if m:
            tid = m.group(1)
            trash = os.path.join(APP.out_root(), ".trash")
            try:
                src = safe_join(trash, tid)
            except ValueError:
                return self._err("Invalid path.", 400)
            if os.path.isdir(src):
                self.server.wiki().forget_trashed([tid])
                shutil.rmtree(src)
                self.server.wiki_wakeup.set()
            return self._json({"ok": True})

        m = re.match(r"^/api/sessions/([^/]+)/email$", path)
        if m:
            from insights import summary_email
            det = session_detail(m.group(1))
            if not det.get("summary"):
                return self._err("This meeting has no notes yet.")
            client = LLMClient(APP.cfg)
            text = summary_email(client, det["summary"], det)
            return self._json({"ok": True, "text": text})

        m = re.match(r"^/api/sessions/([^/]+)/ask$", path)
        if m:
            from insights import ask
            det = session_detail(m.group(1))
            utts = det.get("utterances") or []
            if not utts:
                return self._err("This meeting has no transcript yet.")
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
            wiki = self.server.wiki()
            excluded = set(wiki.policy["excluded"])
            for m in list_sessions():
                if m["id"] in excluded:
                    continue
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
                return self._err("Question can't be empty.")
            ids = body.get("session_ids") or []
            wiki = self.server.wiki()
            policy = wiki.policy
            cfg = APP.cfg
            sources = wiki.sources()
            scope = wiki.chat_scope(cfg, policy, sources, ids)

            def scope_changed():
                current = self.server.wiki()
                return current.chat_scope(APP.cfg, current.policy, current.sources(), ids) != scope

            wiki_context = wiki.context(q, ids=ids)
            allowed = set(sources) if policy["mode"] != "off" else None
            ctx_parts = [wiki_context] if wiki_context else []
            for m in ([] if wiki_context else list_sessions()):
                if m["id"] in policy["excluded"] or (ids and m["id"] not in ids) or (allowed is not None and m["id"] not in allowed):
                    continue
                utts = _utterances_of(m["dir"])
                if not utts:
                    continue
                ctx_parts.append(f"=== 会议《{m['title']}》（{m['started_at']}）===\n"
                                 + transcript_text(utts, limit_chars=6000))
                if len(ctx_parts) >= 6:
                    break
            if not ctx_parts:
                return self._err("No meeting content available.")
            if scope_changed():
                return self._err("The meeting scope changed. Please ask again.")
            history = body.get("history") if body.get("scope") == scope else []
            text = ask(LLMClient(cfg), q, "\n\n".join(ctx_parts), history)
            if scope_changed():
                return self._err("The meeting scope changed. Please ask again.")
            return self._json({"ok": True, "text": text, "scope": scope})

        # ---- 设备
        if path == "/api/devices/probe/start":
            from voice_record import LevelProbe, list_devices
            dev_id = body.get("id")
            loopbacks, mics = list_devices()
            dev = next((d for d in loopbacks + mics if d["id"] == dev_id), None)
            # 设备枚举期间可能已经开始录音，与 /api/session/start 保持相同的加锁顺序。
            with APP.lock, APP.probe_lock:
                if APP.session is not None and APP.session.ended_at is None:
                    return self._err("A meeting is already in progress.", 409)
                if dev is not None:
                    if not APP.stop_probes(dev_id):
                        return self._err("Audio input is still closing. Try again in a moment.", 409)
                    p = LevelProbe(dev["obj"])
                    p.start()
                    APP.probes[dev_id] = p
            return self._json({"ok": True, "found": dev is not None})

        if path == "/api/devices/probe/stop":
            dev_id = body.get("id") or None
            with APP.probe_lock:
                if not APP.stop_probes(dev_id):
                    return self._err("Audio input is still closing. Try again in a moment.", 409)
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
            with APP.lock:
                patch = body.get("settings") or {}
                APP.save_cfg(patch)
                if "replacements" in patch and APP.session and not APP.session.ended_at:
                    APP.session.update_replacements(APP.cfg["replacements"])
            self.server.wiki_wakeup.set()
            return self._json({"ok": True, "settings": self._settings_payload()})

        if path == "/api/llm/models":
            return self._json(self._llm_models(self._draft_llm(body)))

        if path == "/api/llm/test":
            client = LLMClient({"llm": self._draft_llm(body)})
            try:
                t0 = time.time()
                if not client.enabled:
                    return self._err("Check the model name, endpoint and API key.")
                from insights import live_insights
                result = live_insights(client, [{"speaker": "Test", "text": "模拟会议：交付日期未定，负责人尚未明确。"}])
                if not result["general_questions"] and not result["topic_questions"]:
                    return self._err("Connected, but the model returned no questions for the test meeting.")
                return self._json({"ok": True, "seconds": round(time.time() - t0, 2), "model": client.model})
            except Exception as e:
                return self._json({"ok": False, "error": model_error_message(e)})

        if path == "/api/quit":
            result = self.server.request_quit(body.get("confirm") is True)
            if result.get("recording"):
                return self._err("Finish the recording before quitting.", 409)
            return self._json({"ok": True, **result})

        self._err("not found", 404)


# ------------------------------------------------------------------ 启动

def free_port(preferred: int = 8765) -> int:
    cands = list(range(preferred, preferred + 11)) + [0]
    for p in cands:
        try:
            with socket.socket() as s:
                s.bind(("127.0.0.1", p))
                return s.getsockname()[1]
        except OSError:
            continue
    return preferred


class MeetingServer(ThreadingHTTPServer):
    def __init__(self, *args):
        super().__init__(*args)
        self.quit_requested = threading.Event()
        self.wiki_wakeup = threading.Event()
        self.wiki_stopped = threading.Event()
        self._wiki_lock = threading.Lock()
        self._wiki = None
        self.wiki_wakeup.set()  # Resume any unfinished work on startup.
        threading.Thread(target=self._maintain_wiki, daemon=True).start()

    def wiki(self):
        root = APP.out_root()
        with self._wiki_lock:
            if self._wiki is None or str(self._wiki.root) != os.path.realpath(root):
                self._wiki = MeetingWiki(root)
            return self._wiki

    def transcript_ready(self, directory, title):
        try:
            wiki = self.wiki()
            path = Path(directory).resolve()
            if path.parent == wiki.root and wiki.queue(path.name, title):
                self.wiki_wakeup.set()
        except Exception:
            # A Wiki error must not discard the transcript or prevent notes.
            LOG.warning("会议 Wiki 暂时不可用，将在后台重试")

    def wiki_activity(self):
        try:
            return self.wiki().activity()
        except (OSError, ValueError, KeyError, TypeError):
            return {"mode": "unavailable", "state": "retry", "session_id": "", "title": ""}

    def request_quit(self, confirmed, *, console=False):
        with APP.lock:
            recording = APP.session is not None and APP.session.ended_at is None
            if recording and not console:
                return {"recording": True}
            if not confirmed:
                processing = [sid for sid, job in APP.jobs.items() if job["running"]]
                activity = self.wiki_activity()
                if recording or processing or activity["state"] in ("queued", "indexing", "learning", "writing", "retry"):
                    return {"confirmation_required": True, "processing": processing, "wiki_activity": activity}
            if recording:
                APP.session.stop()
            self.quit_requested.set()
            return {"confirmation_required": False}

    def _maintain_wiki(self):
        while True:
            self.wiki_wakeup.wait(30)
            self.wiki_wakeup.clear()
            if self.wiki_stopped.is_set():
                return
            try:
                cfg = APP.cfg
                self.wiki().update(cfg, current=lambda: cfg is APP.cfg and not self.wiki_stopped.is_set())
            except Exception:
                LOG.warning("会议 Wiki 本轮更新未完成，将自动重试")

    def server_close(self):
        self.wiki_stopped.set()
        self.wiki_wakeup.set()
        super().server_close()


def serve(port: int) -> ThreadingHTTPServer:
    httpd = MeetingServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    return httpd
