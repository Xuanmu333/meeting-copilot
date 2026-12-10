# -*- coding: utf-8 -*-
"""公共模块：配置、日志、WAV 读写、重采样、LLM 客户端。

被 voice_record.py / realtime.py / transcribe.py 共用。
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
import wave
from math import gcd

import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 控制台按 UTF-8 输出，避免中文/符号在 GBK 下报错
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ---------------------------------------------------------------- 配置

def load_config(path: str | None = None) -> dict:
    path = path or os.environ.get("VOICE_RECORD_CONFIG") or os.path.join(BASE_DIR, "config.json")
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    llm = cfg.setdefault("llm", {})
    # 环境变量优先级高于配置文件，方便临时切换网关/模型
    if os.environ.get("LLM_API_KEY"):
        llm["api_key"] = os.environ["LLM_API_KEY"]
    if os.environ.get("LLM_BASE_URL"):
        llm["base_url"] = os.environ["LLM_BASE_URL"]
    if os.environ.get("LLM_MODEL"):
        llm["model"] = os.environ["LLM_MODEL"]
    if os.environ.get("LLM_PROXY"):
        llm["proxy"] = os.environ["LLM_PROXY"]
    return cfg


def resolve_path(p: str) -> str:
    """相对路径一律相对项目根目录，保证文件夹整体可移动。"""
    return p if os.path.isabs(p) else os.path.join(BASE_DIR, p)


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
            raise ValueError(f"{path}: 仅支持 16-bit WAV，当前 {sw * 8} bit")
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

class LLMClient:
    """OpenAI 兼容的 chat/completions 客户端（走公司代理）。"""

    def __init__(self, cfg: dict):
        c = cfg.get("llm", {}) or {}
        self.base_url = (c.get("base_url") or "").rstrip("/")
        self.api_key = c.get("api_key") or ""
        self.model = c.get("model") or ""
        self.proxy = c.get("proxy") or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
        self.timeout = float(c.get("timeout_seconds", 180))
        self.temperature = float(c.get("temperature", 0.2))
        self.max_input_chars = int(c.get("max_input_chars", 24000))
        self.enabled = bool(self.base_url and self.api_key and self.model)
        if self.proxy:
            self.opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy})
            )
        else:
            self.opener = urllib.request.build_opener()

    def chat(self, messages: list[dict], max_tokens: int = 2000,
             temperature: float | None = None, retries: int = 3) -> str:
        if not self.enabled:
            raise RuntimeError("LLM 未配置（config.json 的 llm.base_url / api_key / model）")
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": self.temperature if temperature is None else temperature,
            "stream": False,
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        url = self.base_url + "/chat/completions"
        last_err: Exception | None = None
        for attempt in range(retries):
            try:
                req = urllib.request.Request(
                    url, data=data,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                )
                with self.opener.open(req, timeout=self.timeout) as r:
                    body = json.loads(r.read().decode("utf-8"))
                msg = body["choices"][0]["message"]
                text = (msg.get("content") or "").strip()
                if not text:
                    # 部分模型把内容放在 reasoning_content
                    text = (msg.get("reasoning_content") or "").strip()
                if text:
                    return text
                last_err = RuntimeError("模型返回空内容")
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
                last_err = RuntimeError(f"HTTP {e.code}: {detail}")
            except Exception as e:
                last_err = e
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"LLM 调用失败：{last_err}")
