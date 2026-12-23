# -*- coding: utf-8 -*-
"""识别引擎抽象层：SenseVoice（默认）/ Paraformer / Whisper。

三者统一输出同一结构，方便上层（realtime.py / transcribe.py）无缝切换：

    [{"start": float, "end": float, "text": str,
      "words": [{"s": float, "e": float, "w": str}, ...]}, ...]

选型说明（中文会议场景）：
  * sensevoice  阿里 SenseVoice-Small，中文 CER 约 7.8%，CPU 约 17× 实时，
                原生支持中英日韩粤混说 —— 默认推荐
  * paraformer  阿里 Paraformer-zh，纯中文，带字级时间戳；英文词识别差
  * whisper     OpenAI Whisper，英文/多语种更强，中文错字率约 2.5 倍于 SenseVoice

注意：SenseVoice / Paraformer 在 sherpa-onnx 下不支持热词注入，
热词由 transcribe.py 的 LLM 纠错环节兜底。
"""
from __future__ import annotations

import os
import threading

import numpy as np

from common import QWEN_LARGE_DIR, QWEN_ASR_DIR, get_logger, realtime_backend, resolve_path

LOG = get_logger("asr")

SR = 16000


# ------------------------------------------------------------------ 切段

def chunk_by_energy(audio: np.ndarray, max_sec: float = 8.0, min_sil: float = 0.3,
                    thr_db: float = -45.0, frame_sec: float = 0.02):
    """按能量把音频切成"话轮"片段，返回 [(起始秒, 片段)]。

    SenseVoice / Paraformer 这类 CTC 非自回归模型对长输入会明显退化
    （实测 18 秒整段只输出最后一句），所以必须先按静音切成短片段再识别。
    做法：先用 ≥min_sil 的静音把语音切成独立话轮，再把相邻话轮合并到 ≤max_sec。
    """
    n_frame = int(SR * frame_sec)
    frames = len(audio) // n_frame
    if frames < 2:
        return [(0.0, audio)]

    trimmed = audio[:frames * n_frame].reshape(frames, n_frame)
    rms = np.sqrt(np.mean(trimmed.astype(np.float64) ** 2, axis=1))
    db = 20 * np.log10(np.maximum(rms, 1e-6))
    voiced = db > thr_db
    if not voiced.any():
        return []

    # 1) 找出被静音隔开的独立话轮
    min_sil_f = max(1, int(min_sil / frame_sec))
    runs: list[tuple[int, int]] = []
    start, last, gap = None, None, 0
    for i in range(frames):
        if voiced[i]:
            if start is None:
                start = i
            last, gap = i, 0
        elif start is not None:
            gap += 1
            if gap >= min_sil_f:
                runs.append((start, last + 1))
                start, last, gap = None, None, 0
    if start is not None:
        runs.append((start, last + 1))

    # 2) 相邻话轮合并，但不超过 max_sec
    max_f = max(1, int(max_sec / frame_sec))
    merged: list[tuple[int, int]] = []
    for s, e in runs:
        if merged and e - merged[-1][0] <= max_f:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))

    pad = 2  # 前后各留 40ms，避免切掉字头字尾
    out = []
    for s, e in merged:
        s2 = max(0, s - pad)
        e2 = min(frames, e + pad)
        if (e2 - s2) * frame_sec < 0.2:
            continue
        # Continuous speech may never reach the silence threshold. Split near
        # the quietest frame before the limit, keeping all samples exactly once.
        while e2 - s2 > max_f:
            lo = s2 + max(1, max_f * 3 // 4)
            hi = min(s2 + max_f, e2 - 1)
            cut = lo + int(np.argmin(rms[lo:hi+1]))
            out.append((s2 * frame_sec, audio[s2 * n_frame:cut * n_frame]))
            s2 = cut
        out.append((s2 * frame_sec, audio[s2 * n_frame:e2 * n_frame]))
    return out


# ------------------------------------------------------------------ 基类

class BaseEngine:
    name = "base"

    def transcribe(self, audio16: np.ndarray, chunk: bool = True) -> list[dict]:
        raise NotImplementedError


# ------------------------------------------------------------------ Qwen 实时转写

# Transformers temporarily changes how PyTorch creates parameters during
# from_pretrained. Serialize loads only, never capture or transcription.
_qwen_load_lock = threading.Lock()


class QwenRealtimeEngine(BaseEngine):
    name = "Qwen3-ASR-0.6B"

    def __init__(self, cfg: dict, large=False):
        import torch
        from qwen_asr import Qwen3ASRModel

        self.name = "Qwen3-ASR-1.7B" if large else "Qwen3-ASR-0.6B"
        folder = resolve_path(QWEN_LARGE_DIR if large else QWEN_ASR_DIR)
        if not os.path.isfile(os.path.join(folder, "model.safetensors.index.json" if large else "model.safetensors")):
            raise FileNotFoundError("Qwen model is missing. Run: python setup_models.py (add --large for 1.7B)")
        device = "cpu"
        if torch.cuda.is_available():
            device = "cuda"
        elif torch.backends.mps.is_available():
            device = "mps"
        if device == "cpu":
            torch.set_num_threads(max(1, int(cfg.get("asr", {}).get("cpu_threads", 8))))
        self.model = Qwen3ASRModel.from_pretrained(
            folder, device_map=device, dtype=torch.float32 if device == "cpu" else torch.float16,
            local_files_only=True, max_inference_batch_size=1, max_new_tokens=256,
        )
        lang = cfg.get("asr", {}).get("language", "auto")
        self.language = {"auto": None, "zh": "Chinese", "en": "English"}.get(lang, lang)
        self.context = "、".join(cfg.get("hotwords") or [])

    def transcribe(self, audio16: np.ndarray, chunk: bool = True) -> list[dict]:
        audio = np.ascontiguousarray(audio16, dtype=np.float32)
        if not audio.size:
            return []
        if chunk:
            out = []
            for offset, piece in chunk_by_energy(audio16):
                for row in self.transcribe(piece, chunk=False):
                    row["start"] += offset
                    row["end"] += offset
                    out.append(row)
            return out
        result = self.model.transcribe(audio=(audio, SR), language=self.language, context=self.context)
        text = result[0].text.strip() if result else ""
        return [{"start": 0.0, "end": len(audio) / SR, "text": text, "words": []}] if text else []


# ------------------------------------------------------------------ SenseVoice

class SenseVoiceEngine(BaseEngine):
    name = "sensevoice"

    def __init__(self, cfg: dict, realtime: bool = False):
        import sherpa_onnx

        asr = cfg.get("asr", {})
        key = "sensevoice_model_realtime" if realtime and asr.get("sensevoice_model_realtime") else "sensevoice_model"
        model = resolve_path(asr.get(key, ""))
        tokens = resolve_path(asr.get("sensevoice_tokens", ""))
        for label, path in (("model", model), ("tokens", tokens)):
            if not os.path.isfile(path):
                raise FileNotFoundError(f"SenseVoice {label} missing: {path}\nRun first: python setup_models.py")
        lang = asr.get("language", "auto")
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=model,
            tokens=tokens,
            num_threads=int(asr.get("cpu_threads", 8)),
            language="auto" if lang in (None, "", "auto") else lang,
            use_itn=True,
            provider="cpu",
        )
        self.max_chunk = float(asr.get("max_chunk_seconds", 25.0))

    def _decode(self, seg: np.ndarray):
        stream = self.recognizer.create_stream()
        stream.accept_waveform(SR, np.ascontiguousarray(seg, dtype=np.float32))
        self.recognizer.decode_stream(stream)
        return stream.result

    def transcribe(self, audio16: np.ndarray, chunk: bool = True) -> list[dict]:
        audio16 = np.ascontiguousarray(audio16, dtype=np.float32)
        pieces = chunk_by_energy(audio16, self.max_chunk) if chunk else [(0.0, audio16)]
        out = []
        for start, seg in pieces:
            r = self._decode(seg)
            text = (getattr(r, "text", "") or "").strip()
            if not text:
                continue
            dur = len(seg) / SR
            tokens = list(getattr(r, "tokens", []) or [])
            stamps = list(getattr(r, "timestamps", []) or [])
            words = []
            if tokens and len(stamps) == len(tokens):
                for i, tok in enumerate(tokens):
                    s = float(stamps[i])
                    e = float(stamps[i + 1]) if i + 1 < len(stamps) else dur
                    words.append({"s": start + s, "e": start + min(e, dur), "w": tok})
            else:
                # 没有时间戳就按字数均分，至少保证说话人归属不会整体错位
                n = max(1, len(text))
                step = dur / n
                words = [{"s": start + i * step, "e": start + (i + 1) * step, "w": ch}
                         for i, ch in enumerate(text)]
            out.append({
                "start": words[0]["s"] if words else start,
                "end": words[-1]["e"] if words else start + dur,
                "text": text,
                "words": words,
            })
        return out


# ------------------------------------------------------------------ Paraformer

class ParaformerEngine(BaseEngine):
    name = "paraformer"

    def __init__(self, cfg: dict):
        import sherpa_onnx

        asr = cfg.get("asr", {})
        model = resolve_path(asr.get("paraformer_model", ""))
        tokens = resolve_path(asr.get("paraformer_tokens", ""))
        if not (os.path.exists(model) and os.path.exists(tokens)):
            raise FileNotFoundError(f"Paraformer model missing: {model}\nRun first: python setup_models.py")
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=model,
            tokens=tokens,
            num_threads=int(asr.get("cpu_threads", 8)),
            provider="cpu",
        )
        self.max_chunk = float(asr.get("max_chunk_seconds", 25.0))

    def transcribe(self, audio16: np.ndarray, chunk: bool = True) -> list[dict]:
        audio16 = np.ascontiguousarray(audio16, dtype=np.float32)
        pieces = chunk_by_energy(audio16, self.max_chunk) if chunk else [(0.0, audio16)]
        out = []
        for start, seg in pieces:
            stream = self.recognizer.create_stream()
            stream.accept_waveform(SR, seg)
            self.recognizer.decode_stream(stream)
            r = stream.result
            text = (getattr(r, "text", "") or "").strip()
            if not text:
                continue
            dur = len(seg) / SR
            tokens = list(getattr(r, "tokens", []) or [])
            stamps = list(getattr(r, "timestamps", []) or [])
            if tokens and len(stamps) == len(tokens):
                words = [{"s": start + float(stamps[i]),
                          "e": start + (float(stamps[i + 1]) if i + 1 < len(stamps) else dur),
                          "w": tokens[i]} for i in range(len(tokens))]
            else:
                n = max(1, len(text))
                step = dur / n
                words = [{"s": start + i * step, "e": start + (i + 1) * step, "w": ch}
                         for i, ch in enumerate(text)]
            out.append({"start": words[0]["s"], "end": words[-1]["e"],
                        "text": text, "words": words})
        return out


# ------------------------------------------------------------------ Whisper

class WhisperEngine(BaseEngine):
    name = "whisper"

    def __init__(self, cfg: dict, model_override: str | None = None):
        from faster_whisper import WhisperModel

        asr = cfg.get("asr", {})
        name = model_override or asr.get("model", "large-v3-turbo")
        LOG.info("加载 Whisper 模型：%s", name)
        self.model = WhisperModel(
            name,
            device=asr.get("device", "cpu"),
            compute_type=asr.get("compute_type", "int8"),
            cpu_threads=int(asr.get("cpu_threads", 8)),
            download_root=resolve_path(asr.get("download_root", "models/whisper")),
        )
        self.cfg = cfg
        self.language = asr.get("language", "zh")
        self.beam_size = int(asr.get("beam_size", 5))
        self.prompt = None

    def set_prompt(self, prompt: str | None):
        self.prompt = prompt

    def transcribe(self, audio16: np.ndarray, chunk: bool = True) -> list[dict]:
        segments, _info = self.model.transcribe(
            np.ascontiguousarray(audio16, dtype=np.float32),
            language=None if self.language in ("auto", "", None) else self.language,
            beam_size=self.beam_size,
            initial_prompt=self.prompt,
            condition_on_previous_text=False,
            temperature=0.0,
            word_timestamps=True,
            vad_filter=chunk,
            vad_parameters={"min_silence_duration_ms": 500},
        )
        out = []
        for s in segments:
            words = [{"s": float(w.start), "e": float(w.end), "w": w.word}
                     for w in (s.words or [])]
            out.append({
                "start": float(s.start),
                "end": float(s.end),
                "text": (s.text or "").strip(),
                "words": words,
            })
        return out


# ------------------------------------------------------------------ 工厂

def create_engine(cfg: dict, backend: str | None = None,
                  model_override: str | None = None, realtime: bool = False) -> BaseEngine:
    backend = (backend or (realtime_backend(cfg) if realtime else cfg.get("asr", {}).get("backend", "sensevoice"))).lower()
    if backend in ("qwen3-asr-0.6b", "qwen3-asr-1.7b"):
        with _qwen_load_lock:
            return QwenRealtimeEngine(cfg, large=backend == "qwen3-asr-1.7b")
    if backend in ("sensevoice", "sense_voice", "sv"):
        return SenseVoiceEngine(cfg, realtime=realtime)
    if backend in ("paraformer", "pf"):
        return ParaformerEngine(cfg)
    if backend in ("whisper", "fw", "faster-whisper"):
        return WhisperEngine(cfg, model_override)
    raise ValueError(f"Unknown speech engine: {backend} (choose sensevoice / paraformer / whisper)")
