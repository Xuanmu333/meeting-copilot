# -*- coding: utf-8 -*-
"""公共模块：配置、日志、WAV 读写、重采样、LLM 客户端。

被 voice_record.py / realtime.py / transcribe.py 共用。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from math import gcd

import numpy as np

from llm_providers import apply_environment

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 控制台按 UTF-8 输出，避免中文/符号在 GBK 下报错
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ---------------------------------------------------------------- 配置

def ensure_config_file(path: str | None = None) -> str:
    """确保配置文件存在：默认 config.json 缺失时自动从 config.example.json 复制一份。"""
    cfg_path = path or os.environ.get("VOICE_RECORD_CONFIG") or os.path.join(BASE_DIR, "config.json")
    if not os.path.exists(cfg_path):
        example = os.path.join(BASE_DIR, "config.example.json")
        if os.path.exists(example):
            os.makedirs(os.path.dirname(os.path.abspath(cfg_path)), exist_ok=True)
            shutil.copyfile(example, cfg_path)
    return cfg_path


def load_config(path: str | None = None) -> dict:
    cfg_path = ensure_config_file(path)
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    from voice_profiles import V2
    dia = cfg.setdefault("diarization", {})
    if dia.get("embedding_model") == "models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx" and os.path.isfile(resolve_path(V2)):
        dia["embedding_model"] = V2
    llm = cfg.setdefault("llm", {})
    apply_environment(llm)
    return cfg


def terms(text):
    words = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower())
    return {part for word in words for part in
            ([word] if word.isascii() or len(word) == 1 else
             [word[i:i+2] for i in range(len(word)-1)])}


def resolve_path(p: str) -> str:
    """相对路径一律相对项目根目录，保证文件夹整体可移动。"""
    return p if os.path.isabs(p) else os.path.join(BASE_DIR, p)


def safe_join(root: str, *parts: str) -> str:
    """安全拼接路径，防止 ../ 越界访问目录外的文件。"""
    root_abs = os.path.abspath(root)
    full = os.path.abspath(os.path.join(root_abs, *parts))
    if os.path.commonpath([root_abs, full]) != root_abs:
        raise ValueError("Invalid path")
    return full


def open_path_in_os(path: str) -> None:
    """跨平台打开本地文件或文件夹。"""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


QWEN_ASR_DIR = "models/Qwen3-ASR-0.6B"
QWEN_ASR_FILES = ("model.safetensors", "config.json", "preprocessor_config.json",
                  "tokenizer_config.json", "vocab.json", "merges.txt",
                  "generation_config.json", "chat_template.json")


QWEN_LARGE_DIR = "models/Qwen3-ASR-1.7B"
QWEN_LARGE_FILES = ("model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors",
                    "model.safetensors.index.json", *QWEN_ASR_FILES[1:])


def realtime_backend(cfg: dict) -> str:
    return (cfg.get("realtime", {}).get("backend") or cfg.get("asr", {}).get("backend") or "sensevoice").lower()


def check_models_status(cfg: dict) -> dict:
    """检查当前配置所需的本地 ONNX / Whisper 模型是否已就绪。"""
    asr = cfg.get("asr", {}) or {}
    dia = cfg.get("diarization", {}) or {}
    backend = (asr.get("backend") or "sensevoice").lower()

    items: list[dict] = []

    def add(key: str, label: str, rel_path: str, required: bool = True):
        full = resolve_path(rel_path) if rel_path else ""
        exists = bool(full and os.path.isfile(full))
        items.append({
            "key": key,
            "label": label,
            "path": rel_path,
            "exists": exists,
            "required": required,
        })

    if dia.get("community"):
        add("community", "Community-1", "models/community-1/config.yaml")
    else:
        add("diar_seg", "Speaker segmentation (pyannote)", dia.get("segmentation_model", ""), required=True)
    add("diar_emb", "Speaker embedding (ERES2Net)", dia.get("embedding_model", ""), required=True)

    live = realtime_backend(cfg) if cfg.get("realtime", {}).get("enabled", True) else None
    engines = {backend, live}
    if "qwen3-asr-1.7b" in engines:
        for name in QWEN_LARGE_FILES:
            add("qwen_large_" + name, "Qwen3-ASR-1.7B " + name, QWEN_LARGE_DIR + "/" + name)
    if "qwen3-asr-0.6b" in engines:
        items.append({"key": "asr_qwen", "label": "Qwen3-ASR-0.6B", "path": QWEN_ASR_DIR,
                      "exists": all(os.path.isfile(os.path.join(resolve_path(QWEN_ASR_DIR), f))
                                    for f in QWEN_ASR_FILES), "required": True})
    if engines.intersection(("sensevoice", "sense_voice", "sv")):
        if backend in ("sensevoice", "sense_voice", "sv"):
            add("asr_model", "SenseVoice (post-meeting)", asr.get("sensevoice_model", ""))
        if live in ("sensevoice", "sense_voice", "sv"):
            add("asr_rt", "SenseVoice (realtime)", asr.get("sensevoice_model_realtime") or asr.get("sensevoice_model", ""))
        add("asr_tokens", "SenseVoice tokens", asr.get("sensevoice_tokens", ""), required=True)
    if engines.intersection(("paraformer", "pf")):
        add("asr_model", "Paraformer model", asr.get("paraformer_model", ""), required=True)
        add("asr_tokens", "Paraformer tokens", asr.get("paraformer_tokens", ""), required=True)
    if engines.intersection(("whisper", "fw", "faster-whisper")):
        root = resolve_path(asr.get("download_root", "models/whisper"))
        name = asr.get("model", "large-v3-turbo")
        found = False
        if os.path.isdir(root):
            for dirpath, _dirs, files in os.walk(root):
                if "model.bin" in files and name.split("-")[0] in dirpath.lower():
                    found = True
                    break
        items.append({
            "key": "asr_model",
            "label": f"Whisper model ({name})",
            "path": asr.get("download_root", "models/whisper"),
            "exists": found,
            "required": True,
        })

    ready = all(it["exists"] for it in items if it["required"])
    missing = [it["label"] for it in items if it["required"] and not it["exists"]]
    return {
        "backend": backend,
        "ready": ready,
        "missing": missing,
        "items": items,
    }


def ensure_com() -> None:
    """Windows 下音频设备走 COM，线程里必须先初始化，否则报 0x800401f0。

    soundcard 只在主线程里"碰巧"能用；HTTP 工作线程、录音采集线程都必须显式初始化。
    """
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.ole32.CoInitialize(None)
    except Exception:
        pass


def get_logger(name: str, logfile: str | None = None) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    if logfile:
        fh = logging.FileHandler(logfile, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    return logger


# ---------------------------------------------------------------- 时间格式

def fmt_ts(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


# ---------------------------------------------------------------- 音频

def read_wav_float(path: str) -> tuple[np.ndarray, int]:
    """读取 16-bit WAV，返回 (单声道 float32 [-1,1], 采样率)。多声道取平均。"""
    with wave.open(path, "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        n = wf.getnframes()
        sw = wf.getsampwidth()
        if sw != 2:
            raise ValueError(f"{path}: only 16-bit WAV is supported (got {sw * 8}-bit)")
        raw = wf.readframes(n)
    data = np.frombuffer(raw, dtype=np.int16)
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data.astype(np.float32) / 32768.0, sr


def resample(x: np.ndarray, sr: int, target: int = 16000) -> np.ndarray:
    """多相重采样（48k→16k 为 1/3），抗混叠。"""
    if sr == target:
        return np.asarray(x, dtype=np.float32)
    from scipy.signal import resample_poly

    g = gcd(int(sr), int(target))
    return resample_poly(x, target // g, sr // g).astype(np.float32)


def write_wav_float(path: str, x: np.ndarray, sr: int) -> None:
    pcm = np.clip(np.asarray(x, dtype=np.float32) * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def rms_db(x: np.ndarray) -> float:
    if len(x) == 0:
        return -120.0
    r = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    return 20.0 * np.log10(max(r, 1e-6))


def markdown_to_plain(md: str) -> str:
    """把 Markdown 粗略转成适合纯文本控件显示的样子。

    tkinter 的 Text 不会渲染 Markdown，这里去掉标记但保留层次感：
      * "## 标题"  -> 标题单独一行 + 分隔线
      * "**粗体**" -> 去掉星号
      * "| a | b |" -> "a    b"
    """
    out: list[str] = []
    for raw in (md or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip()
            if title:
                out.append("")
                out.append(title)
                out.append("─" * max(8, min(60, len(title) * 2)))
            continue
        if stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue          # 表格分隔行
            out.append("    ".join(c for c in cells if c))
            continue
        out.append(line.replace("**", "").replace("`", ""))
    return "\n".join(out).strip() + "\n"


# ---------------------------------------------------------------- 热词

def replace_terms(text: str, rules: dict[str, str]) -> str:
    """字面匹配，长词优先。一次替换的结果不再参与匹配。"""
    if not rules:
        return text
    pattern = "|".join(re.escape(w) for w in sorted(rules, key=len, reverse=True) if w)
    return re.sub(pattern, lambda m: rules[m[0]], text) if pattern else text


def build_prompt(cfg: dict, extra_hotwords: list[str] | None = None) -> str | None:
    """把热词拼成 whisper 的 initial_prompt。"""
    words = list(cfg.get("hotwords") or [])
    if extra_hotwords:
        words.extend(extra_hotwords)
    # 去重且保持顺序
    seen, uniq = set(), []
    for w in words:
        w = (w or "").strip()
        if w and w not in seen:
            seen.add(w)
            uniq.append(w)
    if not uniq:
        return None
    tpl = cfg.get("asr", {}).get(
        "prompt_template", "以下是普通话的会议录音，会提到这些专有名词：{hotwords}。"
    )
    return tpl.format(hotwords="、".join(uniq))


def hotword_list(cfg: dict, extra: list[str] | None = None) -> list[str]:
    words = list(cfg.get("hotwords") or []) + list(extra or [])
    out, seen = [], set()
    for w in words:
        w = (w or "").strip()
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    return out


# ---------------------------------------------------------------- LLM

def local_ollama(base):
    return (base or "").rstrip("/") in ("http://127.0.0.1:11434/v1", "http://localhost:11434/v1",
                                        "http://[::1]:11434/v1")


def llm_ready(llm):
    return bool(llm.get("model") and llm.get("base_url") and
                (llm.get("api_key") or local_ollama(llm["base_url"])))


def model_error_message(exc):
    """Return safe diagnostics without the gateway response or request data."""
    text = str(exc)
    status = re.search(r"HTTP (\d{3})", text)
    code = status.group(1) if status else ""
    if code in ("401", "403"):
        return f"Access denied (HTTP {code}). Check your API key and model permissions."
    if code == "402":
        return "Insufficient API balance (HTTP 402). Check billing."
    if code == "429":
        return "Request limit reached (HTTP 429). Try again later."
    if re.search(r"context|too long|too large|上下文|413|maximum length", text, re.I):
        return "The request exceeds the model context limit. Check the model settings."
    if code:
        return f"Model request failed (HTTP {code}). Check the model ID and endpoint."
    if re.search(r"invalid question data|empty response|truncated|incomplete or invalid output", text, re.I):
        return "The model returned incomplete or invalid output. Try again."
    if re.search(r"timeout|timed out", text, re.I):
        return "Model request timed out. Try again."
    return "Model request failed. Test the connection in Settings."


class LLMClient:
    """OpenAI 兼容的 chat/completions 客户端（走公司代理）。"""

    def __init__(self, cfg: dict):
        c = cfg.get("llm", {}) or {}
        self.base_url = (c.get("base_url") or "").rstrip("/")
        self.api_key = c.get("api_key") or ""
        self.model = c.get("model") or ""
        self.anthropic = c.get("provider") == "anthropic"
        self.proxy = c.get("proxy") or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
        self.timeout = float(c.get("timeout_seconds", 180))
        self.temperature = float(c.get("temperature", 0.2))
        self.max_input_chars = int(c.get("max_input_chars", 24000))
        self.note_chars = int(c.get("note_chars", 3200))
        self.enabled = llm_ready(c)
        if local_ollama(self.base_url):
            self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        elif self.proxy:
            self.opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy})
            )
        else:
            self.opener = urllib.request.build_opener()

    def auth_headers(self):
        if self.anthropic:
            return {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        if self.api_key and not local_ollama(self.base_url):
            return {"Authorization": f"Bearer {self.api_key}"}
        return {}

    def chat(self, messages: list[dict], max_tokens: int = 2000,
             temperature: float | None = None, retries: int = 3) -> str:
        if not self.enabled:
            raise RuntimeError("Enter a model name and the provider's API key in AI model settings.")
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": self.temperature if temperature is None else temperature,
            "stream": False,
        }
        if self.anthropic:
            payload.pop("temperature")
            payload["messages"] = [m for m in messages if m["role"] != "system"]
            system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
            if system:
                payload["system"] = system
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        url = self.base_url + ("/messages" if self.anthropic else "/chat/completions")
        last_err: Exception | None = None
        for attempt in range(retries):
            try:
                req = urllib.request.Request(
                    url, data=data,
                    headers={
                        **self.auth_headers(),
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                )
                with self.opener.open(req, timeout=self.timeout) as r:
                    body = json.loads(r.read().decode("utf-8"))
                if self.anthropic:
                    text = "\n".join(block["text"] for block in body["content"] if block.get("type") == "text").strip()
                    if not text:
                        raise ValueError("The model returned an empty response")
                    return text
                msg = body["choices"][0]["message"]
                text = (msg.get("content") or "").strip()
                if body["choices"][0].get("finish_reason") == "length":
                    raise ValueError("Model output truncated by token limit")
                if text:
                    return text
                last_err = RuntimeError("The model returned an empty response")
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read(2048).decode("utf-8", "replace")
                except Exception:
                    pass
                last_err = RuntimeError(model_error_message(f"HTTP {e.code}: {detail}"))
                if e.code in (400, 401, 403, 413, 422):
                    break
            except Exception as e:
                last_err = RuntimeError(model_error_message(e))
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"AI model request failed: {last_err}")
