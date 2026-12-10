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
import shutil
import threading
import time

import numpy as np

from common import get_logger, load_config, resolve_path

LOG = get_logger("session")

# 说话人头像配色（与设计稿一致的一组柔和色）
PALETTE = ["#8b7cf6", "#3b82f6", "#34c38f", "#f59e42", "#f472b6", "#6366f1", "#14b8a6", "#ef4444"]

SILENT_MSG = {
    "mic": "麦克风一直没有信号：对着耳机/麦克风说话试试，或在设置里换一个麦克风",
    "sys": "系统声音一直没有信号：远端可能静音，或回环设备选错了",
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


class LiveSession:
    def __init__(self, cfg: dict, *, title: str, sys_id: str | None, mic_id: str | None,
                 out_root: str, realtime_enabled: bool = True,
                 live_insights_enabled: bool = True):
        self.cfg = cfg
        self.title = (title or "").strip() or time.strftime("会议 %m-%d %H:%M")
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
        self.status = "准备中"
        self.error: str | None = None
        self.warnings: list[str] = []

        self.utterances: list[dict] = []
        self.speakers: dict[str, dict] = {}      # label -> {name, color, role, seconds}
        self.name_map: dict[str, str] = {}       # label -> 显示名（改名/合并后）
        self.markers: list[dict] = []
        self.insights = {"points": [], "actions": [], "issues": []}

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
        from voice_record import list_devices

        loopbacks, mics = list_devices()
        by_id = {d["id"]: d for d in loopbacks + mics}
        self.sys_dev = by_id.get(self.sys_id) if self.sys_id else None
        self.mic_dev = by_id.get(self.mic_id) if self.mic_id else None
        if self.sys_dev is None and loopbacks:
            from voice_record import pick_default
            self.sys_dev = pick_default(loopbacks, "speaker")
        if self.mic_dev is None and mics:
            from voice_record import pick_default
            self.mic_dev = pick_default(mics, "microphone")
        return loopbacks, mics

    # ------------------------------------------------------------ 生命周期

    def start(self):
        loopbacks, mics = self._resolve_devices()
        if self.sys_dev is None and self.mic_dev is None:
            raise RuntimeError("没有可用的音频设备（系统声音和麦克风都没找到）")
        os.makedirs(self.session_dir, exist_ok=True)

        from voice_record import Recorder
        from realtime import RealtimeTranscriber

        if self.realtime_enabled:
            self.rt = RealtimeTranscriber(self.cfg, os.path.join(self.session_dir, "realtime.jsonl"))

        self.recorder = Recorder(self.cfg, self.session_dir,
                                 sys_dev=self.sys_dev, mic_dev=self.mic_dev,
                                 realtime=self.rt)
        self.recorder.start()
        self.started_at = time.time()
        # 设备名先缓存下来：之后每次取快照都不要再碰 COM（跨线程访问会报错）
        for n, t in self.recorder.tracks.items():
            try:
                self.track_names[n] = getattr(t.device, "name", "")
            except Exception:
                self.track_names[n] = ""
        self.status = "实时转写中" if self.realtime_enabled else "录音中（未开实时转写）"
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
                self.warnings = [w for w in self.warnings if not w.startswith("实时转写不可用")]
                self.warnings.append(f"实时转写不可用：{self.rt.error}")
        # 2) 电平与静音告警
        if self.recorder is not None:
            now = time.time()
            for name, tr in self.recorder.tracks.items():
                msg = SILENT_MSG.get(name)
                if msg is None:
                    continue
                rms = float(getattr(tr, "level", 0.0) or 0.0)
                if rms < 1e-4 and not self.paused:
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
        # 3) 实时要点（默认每 45 秒、且有新内容时跑一次）
        if (self.live_insights_enabled and self.rt is not None and self.rt.ready
                and len(self.utterances) >= 3
                and len(self.utterances) != self._last_insight_count
                and time.time() - self._last_insight_at > 45):
            self._last_insight_at = time.time()
            self._last_insight_count = len(self.utterances)
            threading.Thread(target=self._run_insights, daemon=True).start()

    def _run_insights(self):
        try:
            from common import LLMClient
            from insights import live_insights
            client = LLMClient(self.cfg)
            res = live_insights(client, self.utterances)
            with self._lock:
                if res["points"] or res["actions"] or res["issues"]:
                    self.insights = res
        except Exception as e:
            LOG.warning("实时要点失败：%s", e)

    def _add_utterance(self, item: dict):
        label = item.get("speaker") or "?"
        dur = max(0.0, float(item.get("end", 0)) - float(item.get("t", 0)))
        with self._lock:
            sp = self.speakers.get(label)
            if sp is None:
                sp = self.speakers[label] = {
                    "label": label,
                    "name": self.name_map.get(label, label),
                    "color": PALETTE[self._color_idx % len(PALETTE)],
                    "role": "主持人" if not self.speakers else "",
                    "seconds": 0.0,
                }
                self._color_idx += 1
            sp["seconds"] = round(sp["seconds"] + dur, 2)
            self.utterances.append({
                "t": float(item.get("t", 0)),
                "end": float(item.get("end", 0)),
                "speaker": label,
                "text": item.get("text", ""),
                "track": item.get("track", ""),
                "marked": False,
            })

    # ------------------------------------------------------------ 操作

    def mark(self, label: str = "重点") -> dict:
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
        self.status = "已暂停" if self.paused else ("实时转写中" if self.realtime_enabled else "录音中")

    def rename_speaker(self, label: str, name: str):
        name = (name or "").strip()
        if not name:
            return
        with self._lock:
            self.name_map[label] = name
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
            self.name_map.pop(src, None)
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
        self.status = "正在保存录音…"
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
        self.status = "录音已保存，正在生成纪要…"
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
            from insights import structured_summary, struct_to_markdown

            try:
                res = process_session(self.cfg, self.session_dir, do_summary=False,
                                      do_correct=True, progress=say)
                utts = res["utterances"]
            except Exception as e:
                LOG.warning("精修失败，改用实时转写结果：%s", e)
                utts = self._fallback_utterances()
                if not utts:
                    raise
            # 套用界面里改过的说话人名字
            if self.name_map:
                for u in utts:
                    u["speaker"] = self.name_map.get(u["speaker"], u["speaker"])
            self._write_transcript(utts)

            llm_cfg = self.cfg.get("llm", {})
            client = LLMClient(self.cfg)
            if client.enabled:
                say("正在生成会议纪要…")
                struct = structured_summary(
                    client, utts,
                    detail=llm_cfg.get("detail", "standard"),
                    language=llm_cfg.get("output_language", "auto"),
                    custom_prompt=llm_cfg.get("custom_prompt", ""),
                    progress=say)
                with open(os.path.join(self.session_dir, "summary.json"), "w", encoding="utf-8") as f:
                    json.dump(struct, f, ensure_ascii=False, indent=2)
                with open(os.path.join(self.session_dir, "summary.md"), "w", encoding="utf-8") as f:
                    f.write(struct_to_markdown(struct, {"title": self.title,
                                                        "started_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                                                                    time.localtime(self.started_at)),
                                                        "duration": self.elapsed()}))
            else:
                self.post["error"] = "未配置 LLM，只生成了文字稿（设置 → AI 模型设置）"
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

    def _write_transcript(self, utts: list[dict]):
        meta = {"title": self.title,
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started_at)),
                "duration": self.elapsed()}
        try:
            with open(os.path.join(self.session_dir, "session.json"), "r", encoding="utf-8") as f:
                sj = json.load(f)
            meta["started_at"] = sj.get("started_at", meta["started_at"])
        except Exception:
            pass
        with open(os.path.join(self.session_dir, "transcript.json"), "w", encoding="utf-8") as f:
            json.dump({"meta": meta, "utterances": utts}, f, ensure_ascii=False, indent=2)
        lines = ["# 会议文字稿", "", f"- 会议：{self.title}", f"- 时间：{meta['started_at']}", ""]
        for u in utts:
            from common import fmt_ts
            lines.append(f"[{fmt_ts(u['start'])}] **{u['speaker']}**：{u['text']}")
        with open(os.path.join(self.session_dir, "transcript.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    # ------------------------------------------------------------ 快照

    def snapshot(self, since: int = 0) -> dict:
        with self._lock:
            utts = self.utterances[since:]
            speakers = []
            total = sum(sp["seconds"] for sp in self.speakers.values()) or 1.0
            last_speaker = self.utterances[-1]["speaker"] if self.utterances else None
            sys_level = 0.0
            if self.recorder is not None and "sys" in self.recorder.tracks:
                sys_level = level_pct(float(self.recorder.tracks["sys"].level or 0))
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
                    "level": sys_level if sp["label"] == last_speaker else 0.0,
                })
            insights = dict(self.insights)

        tracks = {}
        if self.recorder is not None:
            for n, t in self.recorder.tracks.items():
                tracks[n] = {
                    "name": self.track_names.get(n) or getattr(t.device, "name", "?"),
                    "level": level_pct(float(t.level or 0)),
                    "seconds": round(t.frames_written / t.sr, 2) if t.sr else 0,
                    "error": t.error,
                }
        return {
            "id": self.session_id,
            "title": self.title,
            "dir": self.session_dir,
            "recording": self.recorder is not None and self.ended_at is None,
            "paused": self.paused,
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
            "post": dict(self.post),
            "error": self.error,
        }
