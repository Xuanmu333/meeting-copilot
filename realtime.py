# -*- coding: utf-8 -*-
"""实时转写：录音过程中边录边出文字，并在线区分说话人。

思路：
  1. 录音线程把每 100ms 的音频块投递进来（不阻塞录音）
  2. 能量 VAD 攒成一段（遇到 0.6s 静音或超过 12s 就切段）
  3. 重采样到 16k 送 whisper 识别（带热词提示）
  4. 用声纹模型算 embedding，与已有说话人做余弦比对：
     相似度够高 → 归为同一人；否则新建一个说话人
  5. 结果写 realtime.jsonl，同时推给界面

实时结果只是预览；会议结束后 transcribe.py 会用完整音频重跑一遍，
说话人分离和总结以那一版为准。
"""
from __future__ import annotations

import json
import os
import queue
import threading

import numpy as np
import voice_profiles as voices

from common import build_prompt, get_logger, resolve_path, resample

LOG = get_logger("realtime")

# whisper 在静音/杂音段常见的幻觉文本
JUNK_PATTERNS = (
    "字幕由", "字幕by", "谢谢观看", "请不吝点赞", "订阅转发", "打赏支持",
    "优优独播剧场", "MING PAO", "明镜与点点", "Amara.org", "字幕提供",
)


class RealtimeTranscriber:
    def __init__(self, cfg: dict, out_jsonl: str):
        self.cfg = cfg
        self.out_jsonl = out_jsonl
        rt = cfg.get("realtime", {})
        self.max_segment = float(rt.get("max_segment_seconds", 12.0))
        self.min_silence = float(rt.get("min_silence_seconds", 0.6))
        self.vad_threshold = float(rt.get("vad_rms_threshold", 0.01))
        self.speaker_threshold = float(rt.get("speaker_threshold", 0.55))
        self.prompt = build_prompt(cfg)

        spk = cfg.get("speakers", {})
        self.mic_label = spk.get("mic_label", "Me")
        self.remote_prefix = spk.get("remote_prefix", "Speaker ")
        self.diarize_mic = bool(cfg.get("diarization", {}).get("diarize_mic", False))

        self.q: "queue.Queue" = queue.Queue(maxsize=4000)
        self.ui_q: "queue.Queue" = queue.Queue()
        self.stop_evt = threading.Event()
        self.ready = False
        self.error: str | None = None
        self.dropped = 0
        self.engine = None
        self.extractor = None
        self._speakers = {}
        self.vad = None
        self._buffers: dict[str, dict] = {}
        self._fh = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ 外部接口

    def start(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.out_jsonl)), exist_ok=True)
        self._fh = open(self.out_jsonl, "a", encoding="utf-8")
        self.ui_q.put({"type": "status", "text": "Loading live transcription model…"})
        self._thread = threading.Thread(target=self._run, name="realtime", daemon=True)
        self._thread.start()

    def feed(self, track: str, frames: np.ndarray, t_rel: float, sr: int):
        """由写盘线程调用，必须不阻塞。"""
        try:
            self.q.put_nowait((track, frames, t_rel, sr))
        except queue.Full:
            self.dropped += 1

    def stop(self, timeout: float = 30.0):
        self.stop_evt.set()
        try:
            self.q.put(None, timeout=2.0)
        except queue.Full:
            pass
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                LOG.warning("实时转写线程未在 %ss 内退出", timeout)
        if self.dropped:
            LOG.warning("实时转写丢弃 %d 个音频块（识别跟不上）", self.dropped)

    def drain_ui(self) -> list[dict]:
        items = []
        while True:
            try:
                items.append(self.ui_q.get_nowait())
            except queue.Empty:
                return items

    # ------------------------------------------------------------ 内部

    def _load(self):
        from asr_engine import create_engine

        self.engine = create_engine(self.cfg, realtime=True)
        if hasattr(self.engine, "set_prompt"):
            self.engine.set_prompt(self.prompt)
        LOG.info("实时识别引擎：%s", self.engine.name)

        try:
            self.extractor = voices.extractor(self.cfg)
            self.vad = voices.detector()
        except Exception as exc:
            LOG.warning("Voice models unavailable: %s", exc)

    def _run(self):
        try:
            self._load()
            self.ready = True
            self.ui_q.put({"type": "status", "text": f"{self.engine.name} ready, transcribing live…"})
            while True:
                try:
                    item = self.q.get(timeout=0.5)
                except queue.Empty:
                    if self.stop_evt.is_set():
                        break
                    continue
                if item is None:
                    break
                track, frames, t_rel, sr = item
                self._segmenter(track, frames, t_rel, sr)
            self._flush_all()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            LOG.error("实时转写出错：%s", self.error)
            self.ui_q.put({"type": "status", "text": f"Live transcription unavailable: {self.error}"})
        finally:
            self.ready = False
            self.engine = self.vad = self.extractor = None
            if self._fh is not None:
                self._fh.close()
                self._fh = None

    def _segmenter(self, track: str, frames: np.ndarray, t_rel: float, sr: int):
        st = self._buffers.get(track)
        dur = len(frames) / sr
        rms = float(np.sqrt(np.mean(frames.astype(np.float64) ** 2))) if len(frames) else 0.0
        speech = rms > self.vad_threshold

        if st is None:
            if not speech:
                return
            st = self._buffers[track] = {"chunks": [], "start": t_rel, "dur": 0.0,
                                         "silence": 0.0, "sr": sr}
        st["sr"] = sr
        st["chunks"].append(frames)
        st["dur"] += dur
        if speech:
            st["silence"] = 0.0
        else:
            st["silence"] += dur

        if st["silence"] >= self.min_silence or st["dur"] >= self.max_segment:
            self._emit_segment(track, st)
            self._buffers[track] = None

    def _flush_all(self):
        for track in list(self._buffers.keys()):
            st = self._buffers[track]
            if st and st["chunks"]:
                self._emit_segment(track, st)
            self._buffers[track] = None

    def _emit_segment(self, track: str, st: dict):
        audio = np.concatenate(st["chunks"])
        a16 = resample(audio, st["sr"], 16000)
        speech = voices.voiced(self.vad, a16)
        if len(speech) < 1600:      # 不足 0.1s
            return
        try:
            segs = self.engine.transcribe(a16, chunk=False)
            text = "".join(s["text"] for s in segs).strip()
        except Exception as e:
            LOG.warning("实时识别失败：%s", e)
            return

        if not text or self._is_junk(text):
            return

        speaker = self._speaker_for(track, speech)
        result = {
            "t": round(st["start"], 2),
            "end": round(st["start"] + st["dur"], 2),
            "track": track,
            "speaker": speaker,
            "text": text,
        }
        if self._fh is not None:
            self._fh.write(json.dumps(result, ensure_ascii=False) + "\n")
            self._fh.flush()
        self.ui_q.put({"type": "text", "clip": speech[:192000].copy(), **result})
        LOG.info("[%s] %s", speaker, text)

    @staticmethod
    def _is_junk(text: str) -> bool:
        if not text:
            return True
        return len(text) < 40 and any(p in text for p in JUNK_PATTERNS)

    # ------------------------------------------------------------ 说话人

    def _speaker_for(self, track: str, a16: np.ndarray) -> str:
        single_mic = track == "mic" and not self.diarize_mic
        matching = self.cfg.get("diarization", {}).get("recognize_profiles")
        if single_mic and not matching:
            return self.mic_label
        prefix = "Mic " if track == "mic" else self.remote_prefix
        try:
            vec = voices.embedding(self.extractor, a16)
            name = voices.identify(self.cfg, vec, short=len(a16) < 32000) if matching else None
            if name or single_mic:
                return name or self.mic_label
            pool = self._speakers.setdefault(track, voices.SpeakerPool())
            index = pool.assign(vec, len(a16)/16000, self.speaker_threshold)
            return voices.label(prefix, index) if index is not None else prefix + "?"
        except Exception as exc:
            LOG.warning("Speaker matching unavailable: %s", exc)
            return self.mic_label if single_mic else prefix + "?"
