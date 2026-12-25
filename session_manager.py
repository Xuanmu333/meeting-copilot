# -*- coding: utf-8 -*-
"""录音会话状态机：把 Recorder + RealtimeTranscriber 包装成界面可轮询的状态。

界面每 0.7 秒来要一次快照（/api/state），这里负责：
  * 设备选择、开始/暂停/结束
  * 实时转写结果、说话人名册（改名/合并）、标记重点
  * 电平与"麦克风没信号"之类的告警
  * 会议结束后的精修（识别 + 说话人分离 + 结构化纪要）在后台线程跑
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import threading
import time

import numpy as np

from common import llm_ready, get_logger, load_config, replace_terms, resolve_path, safe_join
from meeting_wiki import atomic

LOG = get_logger("session")

# 说话人头像配色（与设计稿一致的一组柔和色）
PALETTE = ["#8b7cf6", "#3b82f6", "#34c38f", "#f59e42", "#f472b6", "#6366f1", "#14b8a6", "#ef4444"]

SILENT_MSG = {
    "mic": "No microphone signal. Try speaking into your headset or mic, or pick another microphone in Settings.",
    "sys": "No system audio signal. Remote participants may be muted, or the wrong loopback device is selected.",
}


def initials_of(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return "?"
    parts = name.replace("_", " ").split()
    if len(parts) >= 2 and all(p.isascii() for p in parts[:2]):
        return (parts[0][:1] + parts[1][:1]).upper()
    return name[:2].upper() if len(name) > 1 and name.isascii() else name[:1]


def level_pct(rms: float) -> float:
    """RMS(0~1) → 0~1 的电平条高度，-60dB 以下算 0。"""
    if rms <= 1e-6:
        return 0.0
    db = 20.0 * np.log10(rms)
    return float(min(1.0, max(0.0, (db + 60.0) / 60.0)))


def create_session_directory(root, base_id):
    """Atomically reserve a folder for a recording or imported audio."""
    os.makedirs(root, exist_ok=True)
    sid = base_id
    suffix = 1
    while True:
        path = safe_join(root, sid)
        try:
            os.mkdir(path)
            return sid, path
        except FileExistsError:
            suffix += 1
            sid = f"{base_id}_{suffix}"


class LiveSession:
    def __init__(self, cfg: dict, *, title: str, sys_id: str | None, mic_id: str | None,
                 out_root: str, realtime_enabled: bool = True,
                 live_insights_enabled: bool = True):
        self.cfg = cfg
        self.title = (title or "").strip() or time.strftime("Meeting %b %d, %H:%M")
        self.out_root = out_root
        self.realtime_enabled = realtime_enabled
        self.live_insights_enabled = live_insights_enabled

        stamp = time.strftime("%Y%m%d-%H%M%S")
        # 目录名只留 ASCII（中文标题存在 session.json 里），避免各种工具处理中文路径出问题
        safe = "".join(ch for ch in self.title if ch.isascii() and (ch.isalnum() or ch in "-_ "))[:40].strip().replace(" ", "_")
        self.session_id = f"{stamp}_{safe}" if safe else stamp
        self.session_dir = os.path.join(out_root, self.session_id)

        self.sys_id = sys_id
        self.mic_id = mic_id
        self.sys_dev = None
        self.mic_dev = None

        self.recorder = None
        self.rt = None
        self.track_names: dict[str, str] = {}
        self.started_at = 0.0
        self.ended_at: float | None = None
        self.paused = False
        self.mic_muted = False
        self.status = "Preparing"
        self.error: str | None = None
        self.warnings: list[str] = []

        self.utterances: list[dict] = []
        self.local_replacements = {}
        self.speakers: dict[str, dict] = {}      # label -> {name, color, role, seconds}
        self.clips = {}
        self.merged = {}
        self.name_map: dict[str, str] = {}       # label -> 显示名（改名/合并后）
        self.markers: list[dict] = []
        self.insights = {"general_questions": [], "topic_questions": []}
        self._insights_running = False
        self.review_topic = ""
        self.wiki = None
        self.transcript_ready = None
        self.review_error = ""
        self._review_pending = False

        self.post = {"running": False, "progress": "", "done": False, "error": None}
        self._lock = threading.Lock()
        self._pump: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._last_insight_at = 0.0
        self._last_insight_count = 0
        self._silent_since: dict[str, float] = {}
        self._color_idx = 0

    # ------------------------------------------------------------ 设备

    def _resolve_devices(self):
        from voice_record import list_devices, pick_default

        loopbacks, mics = list_devices()

        def resolve(devices, selected, kind, label):
            if selected == "__none__":
                return None
            if not selected:
                return pick_default(devices, kind)
            for device in devices:
                if device["id"] == selected:
                    return device
            raise RuntimeError(f"The selected {label} device is no longer available. Choose another device.")

        self.sys_dev = resolve(loopbacks, self.sys_id, "speaker", "system audio")
        self.mic_dev = resolve(mics, self.mic_id, "microphone", "microphone")
        return loopbacks, mics

    # ------------------------------------------------------------ 生命周期

    def start(self):
        loopbacks, mics = self._resolve_devices()
        if self.sys_dev is None and self.mic_dev is None:
            raise RuntimeError("No audio devices available (no system audio or microphone found).")
        self.session_id, self.session_dir = create_session_directory(self.out_root, self.session_id)

        from voice_record import Recorder
        from realtime import RealtimeTranscriber

        if self.realtime_enabled:
            self.rt = RealtimeTranscriber(self.cfg, os.path.join(self.session_dir, "realtime.jsonl"))

        self.recorder = Recorder(self.cfg, self.session_dir,
                                 sys_dev=self.sys_dev, mic_dev=self.mic_dev,
                                 realtime=self.rt)
        self.recorder.start()
        self.started_at = time.time()
        self._save_sidecar()
        # 设备名先缓存下来：之后每次取快照都不要再碰 COM（跨线程访问会报错）
        for n, t in self.recorder.tracks.items():
            try:
                self.track_names[n] = getattr(t.device, "name", "")
            except Exception:
                self.track_names[n] = ""
        self.status = "Live transcribing" if self.realtime_enabled else "Recording (live transcription off)"
        if self.rt is not None:
            self.rt.start()

        self._pump = threading.Thread(target=self._pump_loop, name="state-pump", daemon=True)
        self._pump.start()
        LOG.info("会议开始：%s（%s）", self.title, self.session_dir)

    def _pump_loop(self):
        while not self._stop_evt.is_set():
            try:
                self._pump_once()
            except Exception as e:
                LOG.warning("状态泵异常：%s", e)
            self._stop_evt.wait(0.25)

    def _pump_once(self):
        # 1) 实时转写结果
        if self.rt is not None:
            for item in self.rt.drain_ui():
                if item.get("type") == "text":
                    self._add_utterance(item)
                elif item.get("type") == "status":
                    self.status = item.get("text", self.status)
            if self.rt.error:
                self.warnings = [w for w in self.warnings if not w.startswith("Live transcription unavailable")]
                self.warnings.append(f"Live transcription unavailable: {self.rt.error}")
        # 2) 电平与静音告警
        if self.recorder is not None:
            now = time.time()
            for name, tr in self.recorder.tracks.items():
                msg = SILENT_MSG.get(name)
                if msg is None:
                    continue
                rms = float(getattr(tr, "level", 0.0) or 0.0)
                if rms < 1e-4 and not self.paused and not (name == "mic" and self.mic_muted):
                    self._silent_since.setdefault(name, now)
                else:
                    self._silent_since.pop(name, None)
                limit = 8.0 if name == "mic" else 20.0
                if name in self._silent_since and now - self._silent_since[name] > limit:
                    if msg not in self.warnings:
                        self.warnings.append(msg)
                elif msg in self.warnings:
                    self.warnings.remove(msg)
            for err in self.recorder.errors():
                if err not in self.warnings:
                    self.warnings.append(err)
        # 3) 实时追问（默认每 45 秒、且有新内容时跑一次）
        if (self.live_insights_enabled and self.rt is not None and self.rt.ready
                and not self._insights_running
                and self.utterances
                and len(self.utterances) != self._last_insight_count
                and time.time() - self._last_insight_at > 45):
            self.refresh_insights()

    def update_llm(self, llm, auto=None):
        with self._lock:
            changed = self.cfg.get("llm") != llm
            if changed:
                self.cfg = dict(self.cfg, llm=llm)
                self.insights = {"general_questions": [], "topic_questions": []}
                self.review_error = ""
            was_enabled = self.live_insights_enabled
            if auto is not None:
                self.live_insights_enabled = bool(auto)
            if not self.live_insights_enabled:
                self._review_pending = False
            elif changed or not was_enabled:
                self._last_insight_at = self._last_insight_count = 0
                self._review_pending = self._insights_running

    def refresh_insights(self, topic: str | None = None) -> bool:
        with self._lock:
            if self._stop_evt.is_set():
                return False
            if topic is not None and topic != self.review_topic:
                self.review_topic = topic
                self.insights["topic_questions"] = []
                self._review_pending = self._insights_running
            if self._insights_running or not self.utterances:
                return False
            self._last_insight_at = time.time()
            self._last_insight_count = len(self.utterances)
            self._insights_running = True
            self.review_error = ""
            scope = self.review_topic
        threading.Thread(target=self._run_insights, args=(scope,), daemon=True).start()
        return True

    def _run_insights(self, scope):
        from common import LLMClient, model_error_message
        from insights import live_insights
        from live_evidence import resolve_project
        cfg = self.cfg
        try:
            client = LLMClient(cfg)
            if not client.enabled:
                return
            with self._lock:
                count = len(self.utterances)
                rows = [dict(u, speaker=self.name_map.get(u["speaker"], u["speaker"]))
                        for u in self.utterances[-120:]]
            knowledge = ""
            if self.wiki:
                try:
                    policy = self.wiki.policy
                    if policy["mode"] == "learn":
                        query = scope + " " + " ".join(u["text"] for u in rows[-3:])
                        project = resolve_project([u["text"] for u in rows], self.title, self.wiki.project_names)
                        context = self.wiki.context(query, for_review=True, project=project)
                        if self.wiki.policy == policy:
                            knowledge = context
                except Exception:
                    LOG.warning("Knowledge lookup unavailable for live questions")
            if self._stop_evt.is_set() or cfg is not self.cfg:
                return
            res = live_insights(client, rows, topic=scope, knowledge=knowledge)
            if res.get("knowledge_question"):
                res["question_count"] = count
                if knowledge:
                    res["question_scope"] = self.wiki.scope_id(policy)
            with self._lock:
                if cfg is self.cfg and scope == self.review_topic:
                    self.insights = res
                    self.review_error = ""
        except Exception as exc:
            message = model_error_message(exc)
            LOG.warning("Live questions: %s", message)
            with self._lock:
                if cfg is self.cfg and scope == self.review_topic:
                    self.review_error = message
        finally:
            with self._lock:
                self._insights_running = False
                pending = self._review_pending
                self._review_pending = False
            if pending:
                self.refresh_insights()

    def _add_utterance(self, item: dict):
        label = item.get("speaker") or "?"
        dur = max(0.0, float(item.get("end", 0)) - float(item.get("t", 0)))
        with self._lock:
            label = self.merged.get(label, label)
            # Enrollment during recording can switch the next turn from a cluster to its name.
            if label not in self.speakers:
                label = next((key for key, sp in self.speakers.items() if sp["name"] == label), label)
            if item.get("clip") is not None and not label.endswith("?"):
                from voice_profiles import keep_clip
                keep_clip(self.clips.setdefault(label, []), item["clip"])
            sp = self.speakers.get(label)
            if sp is None:
                sp = self.speakers[label] = {
                    "label": label,
                    "name": self.name_map.get(label, label),
                    "color": PALETTE[self._color_idx % len(PALETTE)],
                    "role": "Host" if not self.speakers else "",
                    "seconds": 0.0,
                }
                self._color_idx += 1
            sp["seconds"] = round(sp["seconds"] + dur, 2)
            self.utterances.append({
                "t": float(item.get("t", 0)),
                "end": float(item.get("end", 0)),
                "speaker": label,
                "text": replace_terms(item.get("text", ""), self.cfg.get("replacements", {})),
                "track": item.get("track", ""),
                "marked": False,
            })

    # ------------------------------------------------------------ 操作

    def update_replacements(self, saved: dict, old="", new="", remember=False):
        with self._lock:
            if old:
                if remember:
                    self.local_replacements.pop(old, None)
                else:
                    self.local_replacements[old] = new
                for row in self.utterances:
                    row["text"] = row["text"].replace(old, new)
                self.insights = {"general_questions": [], "topic_questions": []}
            rules = {**saved, **self.local_replacements}
            if not old and rules == self.cfg.get("replacements", {}):
                return
            self.cfg = dict(self.cfg, replacements=rules)
            if self.live_insights_enabled:
                self._review_pending = self._insights_running
                self._last_insight_at = self._last_insight_count = 0

    def mark(self, label: str = "Highlight") -> dict:
        t = self.elapsed()
        m = {"t": round(t, 2), "label": label}
        with self._lock:
            self.markers.append(m)
            for u in reversed(self.utterances):
                if u["t"] <= t:
                    u["marked"] = True
                    break
        self._save_sidecar()
        return m

    def set_pause(self, paused: bool):
        self.paused = bool(paused)
        if self.recorder is not None:
            self.recorder.set_pause(self.paused)
        self.status = "Paused" if self.paused else ("Live transcribing" if self.realtime_enabled else "Recording")

    def set_mic_muted(self, muted: bool):
        self.mic_muted = bool(muted)
        if self.recorder is not None:
            self.recorder.set_mute("mic", self.mic_muted)
        if self.mic_muted:
            self._silent_since.pop("mic", None)
            msg = SILENT_MSG.get("mic")
            if msg in self.warnings:
                self.warnings.remove(msg)

    def rename_speaker(self, label: str, name: str):
        name = (name or "").strip()
        if not name:
            return
        with self._lock:
            self.name_map[label] = name
            for alias, target in self.merged.items():
                if target == label:
                    self.name_map[alias] = name
            if label in self.speakers:
                self.speakers[label]["name"] = name
        self._save_sidecar()

    def merge_speakers(self, src: str, dst: str):
        if src == dst or src not in self.speakers or dst not in self.speakers:
            return
        with self._lock:
            s, d = self.speakers[src], self.speakers[dst]
            d["seconds"] = round(d["seconds"] + s["seconds"], 2)
            for u in self.utterances:
                if u["speaker"] == src:
                    u["speaker"] = dst
            del self.speakers[src]
            self.merged[src] = dst
            for alias, target in self.merged.items():
                if target == src or alias == src:
                    self.merged[alias] = dst
                    self.name_map[alias] = d["name"]
            combined = self.clips.pop(src, []) + self.clips.get(dst, [])
            self.clips[dst] = sorted(combined, key=lambda pair: -pair[0])[:6]
        self._save_sidecar()

    def elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        end = self.ended_at or time.time()
        return max(0.0, end - self.started_at)

    def _save_sidecar(self):
        """把标题、说话人显示名、标记写进 session.json，刷新页面也不丢。"""
        path = os.path.join(self.session_dir, "session.json")
        try:
            data = {}
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            data["title"] = self.title
            data["speaker_names"] = self.name_map
            data["markers"] = self.markers
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception as e:
            LOG.warning("写 session.json 失败：%s", e)

    def stop(self) -> str:
        if self.recorder is None:
            return self.session_dir
        self.status = "Saving recording…"
        self._stop_evt.set()
        try:
            self.recorder.stop()
        except Exception as e:
            LOG.error("停止录音出错：%s", e)
        if self.rt is not None:
            try:
                self.rt.stop(timeout=20)
                for item in self.rt.drain_ui():
                    if item.get("type") == "text":
                        self._add_utterance(item)
            except Exception as e:
                LOG.warning("停止实时转写出错：%s", e)
        self.ended_at = time.time()
        self.status = "Recording saved. Generating notes…"
        self._save_sidecar()
        self.post["running"] = True
        threading.Thread(target=self._post_process, daemon=True).start()
        return self.session_dir

    # ------------------------------------------------------------ 会后精修

    def _post_process(self):
        def say(msg):
            self.post["progress"] = msg

        try:
            from transcribe import process_session
            from common import LLMClient
            from insights import structured_summary

            extra_hotwords = []
            try:
                res = process_session(self.cfg, self.session_dir, do_summary=False,
                                      do_correct=True, progress=say)
                utts = res["utterances"]
                self.post["warning"] = res.get("refine_warning", "")
                extra_hotwords = res.get("hotwords") or []
            except Exception as e:
                LOG.warning("精修失败，改用实时转写结果：%s", e)
                utts = self._fallback_utterances()
                if not utts:
                    raise
                self.post["warning"] = "Refinement failed. Notes use live captions. Re-transcribe the recording to retry."
            # 套用界面里改过的说话人名字
            if self.name_map:
                for u in utts:
                    u["speaker"] = self.name_map.get(u["speaker"], u["speaker"])
            self._write_transcript(utts, hotwords=extra_hotwords)

            auto_summary = bool(self.cfg.get("ui", {}).get("auto_summary", True))
            llm_cfg = self.cfg.get("llm", {})
            client = LLMClient(self.cfg)
            if not auto_summary:
                say("Transcript ready (auto notes are off in Settings)")
            elif client.enabled:
                say("Generating meeting notes…")
                struct = structured_summary(
                    client, utts, directory=self.session_dir,
                    detail=llm_cfg.get("detail", "standard"),
                    language=llm_cfg.get("output_language", "auto"),
                    custom_prompt=llm_cfg.get("custom_prompt", ""),
                    auto_actions=bool(llm_cfg.get("auto_actions", True)),
                    auto_issues=bool(llm_cfg.get("auto_issues", True)),
                    progress=say)
                from meeting_notes import save_notes
                save_notes(self.session_dir, struct, {
                    "title": self.title, "duration": self.elapsed(),
                    "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started_at)),
                })
                self.post["notes_generated"] = True
            else:
                self.post["error"] = "No AI model configured, so only the transcript was created (Settings → AI model)."
            self.post["done"] = True
        except Exception as e:
            LOG.error("会后处理失败：%s", e)
            self.post["error"] = str(e)
            self.post["done"] = True
        finally:
            self.post["running"] = False

    def _fallback_utterances(self) -> list[dict]:
        out = []
        for u in self.utterances:
            out.append({"start": u["t"], "end": u["end"],
                        "speaker": self.name_map.get(u["speaker"], u["speaker"]),
                        "text": u["text"], "track": u.get("track", "")})
        return out

    def _write_transcript(self, utts: list[dict], hotwords: list[str] | None = None):
        meta = {"title": self.title,
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started_at)),
                "duration": self.elapsed()}
        try:
            with open(os.path.join(self.session_dir, "session.json"), "r", encoding="utf-8") as f:
                sj = json.load(f)
            meta["started_at"] = sj.get("started_at", meta["started_at"])
        except Exception:
            pass
        payload = {"meta": meta, "utterances": utts}
        if hotwords:
            payload["hotwords"] = hotwords
        atomic(Path(self.session_dir) / "transcript.json", json.dumps(payload, ensure_ascii=False, indent=2))
        if self.transcript_ready:
            self.transcript_ready(self.session_dir, self.title)
        lines = ["# 会议文字稿", "", f"- 会议：{self.title}", f"- 时间：{meta['started_at']}", ""]
        for u in utts:
            from common import fmt_ts
            lines.append(f"[{fmt_ts(u['start'])}] **{u['speaker']}**：{u['text']}")
        atomic(Path(self.session_dir) / "transcript.md", "\n".join(lines) + "\n")

    # ------------------------------------------------------------ 快照

    def snapshot(self, since: int = 0) -> dict:
        with self._lock:
            utts = self.utterances[since:]
            speakers = []
            total = sum(sp["seconds"] for sp in self.speakers.values()) or 1.0
            last_utt = self.utterances[-1] if self.utterances else None
            last_speaker = last_utt["speaker"] if last_utt else None
            last_track = last_utt.get("track") if last_utt else None
            sys_level = 0.0
            mic_level = 0.0
            if self.recorder is not None:
                if "sys" in self.recorder.tracks:
                    sys_level = level_pct(float(self.recorder.tracks["sys"].level or 0))
                if "mic" in self.recorder.tracks:
                    mic_level = level_pct(float(self.recorder.tracks["mic"].level or 0))
            active_level = mic_level if last_track == "mic" else (sys_level or mic_level)
            for sp in self.speakers.values():
                speakers.append({
                    "label": sp["label"],
                    "name": sp["name"],
                    "initials": initials_of(sp["name"]),
                    "color": sp["color"],
                    "role": sp["role"],
                    "seconds": sp["seconds"],
                    "percent": round(100.0 * sp["seconds"] / total, 1),
                    "active": sp["label"] == last_speaker and not self.paused,
                    "level": active_level if sp["label"] == last_speaker else 0.0,
                })
            insights = dict(self.insights)
            llm = self.cfg.get("llm", {})
            review = {"topic": self.review_topic, "error": self.review_error, "auto": self.live_insights_enabled,
                      "configured": llm_ready(llm)}

        if self.wiki and not self.ended_at:
            try:
                policy = self.wiki.policy
            except (ValueError, OSError):
                policy = {"mode": "unavailable"}
            review["knowledge_revision"] = self.wiki.revision
            review["knowledge_mode"] = policy["mode"]
            review["knowledge_scope"] = self.wiki.scope_id(policy)
        tracks = {}
        if self.recorder is not None:
            for n, t in self.recorder.tracks.items():
                tracks[n] = {
                    "name": self.track_names.get(n) or getattr(t.device, "name", "?"),
                    "level": level_pct(float(t.level or 0)),
                    "seconds": round(t.frames_written / t.sr, 2) if t.sr else 0,
                    "error": t.error,
                    "muted": bool(t.mute_evt.is_set()),
                }
        return {
            "id": self.session_id,
            "title": self.title,
            "dir": self.session_dir,
            "recording": self.recorder is not None and self.ended_at is None,
            "paused": self.paused,
            "mic_muted": self.mic_muted,
            "language": self.cfg.get("asr", {}).get("language", "auto"),
            "elapsed": round(self.elapsed(), 2),
            "status": self.status,
            "realtime_ready": bool(self.rt and self.rt.ready),
            "tracks": tracks,
            "warnings": list(self.warnings),
            "speakers": speakers,
            "utterances": utts,
            "utterance_total": len(self.utterances),
            "markers": self.markers,
            "insights": insights,
            "review": review,
            "insights_running": self._insights_running,
            "post": dict(self.post),
            "error": self.error,
        }
