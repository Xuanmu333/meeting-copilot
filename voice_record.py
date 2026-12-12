# -*- coding: utf-8 -*-
"""双轨录音：系统声音（远端）+ 麦克风（本地），边录边写盘，可选实时转写。

相对旧版的改动：
  * 流式写盘：不再把整场会议堆在内存里，1 小时会议内存占用恒定
  * 时间对齐：按墙上时钟对齐两轨，丢帧/断流时在"丢的位置"补静音，
    而不是像旧版那样在末尾补零（那会让后面的声音整体错位）
  * 分轨保存 sys.wav / mic.wav，混音可事后生成；不再对系统声音做有损滤波
  * 线程健康检查、出错界面提示、join 带超时（设备挂死不再卡死脚本）
  * 实时电平 + 计时 + 设备选择；可选实时转写（realtime.py）

用法：
    python voice_record.py                      # 图形界面
    python voice_record.py --headless --duration 60 --no-realtime
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
import warnings
import wave
from contextlib import ExitStack, contextmanager

import numpy as np

from common import (BASE_DIR, ensure_com, fmt_ts, get_logger, load_config,
                    markdown_to_plain, open_path_in_os, resolve_path)

LOG = get_logger("record")

# macOS 常见虚拟回环设备名称特征（CoreAudio 不标 isloopback，但可作为系统声音采集源）
VIRTUAL_LOOPBACK_HINTS = (
    "blackhole", "soundflower", "loopback", "vb-cable", "background music",
    "existential audio", "virtual", "stereo mix", "立体声混音",
)


# ------------------------------------------------------------------ 设备

def list_devices():
    """返回 (回环设备列表, 麦克风列表)，元素含 name/id/obj/isloopback。"""
    ensure_com()
    loopbacks, mics = [], []
    try:
        import soundcard as sc
    except Exception as e:  # pragma: no cover
        LOG.error("soundcard 导入失败：%s", e)
        return loopbacks, mics
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            raw_mics = sc.all_microphones(include_loopback=(sys.platform != "darwin"))
        for m in raw_mics:
            is_lb = bool(getattr(m, "isloopback", False))
            if not is_lb and sys.platform == "darwin":
                low = (m.name or "").lower()
                if any(h in low for h in VIRTUAL_LOOPBACK_HINTS):
                    is_lb = True
            item = {
                "name": m.name,
                "id": str(m.id),
                "obj": m,
                "isloopback": is_lb,
            }
            (loopbacks if is_lb else mics).append(item)
    except Exception as e:
        LOG.error("枚举音频设备失败：%s", e)
    return loopbacks, mics


def pick_default(devices, kind):
    """按系统默认设备挑一个；kind = 'speaker' | 'microphone'。"""
    if not devices:
        return None
    try:
        import soundcard as sc
        ref = sc.default_speaker() if kind == "speaker" else sc.default_microphone()
        for d in devices:
            if d["id"] == str(ref.id) or d["name"] == ref.name:
                return d
    except Exception:
        pass
    return devices[0]


def find_device(devices, key):
    """按名称或 id 子串匹配（命令行 --sys-device / --mic-device 用）。"""
    if not key:
        return None
    key = key.lower()
    for d in devices:
        if d["id"].lower() == key or key in d["name"].lower():
            return d
    return None


def _dev_obj(dev):
    """list_devices() 返回的是字典，取出真正的 soundcard 设备对象。"""
    return dev["obj"] if isinstance(dev, dict) else dev


@contextmanager
def open_recorder(device, sr):
    """打开设备支持的输入格式，返回录音流、实际采样率和声道数。"""
    ensure_com()
    dev_ch = int(getattr(device, "channels", 0) or 0)
    dev_sr = int(getattr(device, "samplerate", 0) or 0)
    rates = dict.fromkeys((sr, dev_sr or sr))
    # WASAPI 的单声道请求可能返回失真的数据，先采多声道再混为单声道。
    if sys.platform == "win32":
        channels = dict.fromkeys((max(2, dev_ch), 2, 1))
    else:
        channels = dict.fromkeys((1, 2, dev_ch or 1))
    last = None
    with ExitStack() as stack:
        for rate in rates:
            for ch in channels:
                try:
                    rec = stack.enter_context(device.recorder(samplerate=rate, channels=ch))
                except Exception as e:
                    last = e
                    continue
                yield rec, rate, ch
                return
    raise RuntimeError(f"无法打开设备 {device.name}：{last}") from last


# ------------------------------------------------------------------ 单轨

class Track:
    """一路采集 + 一路写盘。采集线程只管读，写盘线程负责对齐与落盘。"""

    def __init__(self, name, device, sr, block_seconds, path,
                 gap_threshold=0.05, max_gap_fill=30.0, rt_sink=None):
        self.name = name
        self.device = device
        self.sr = int(sr)
        self.block_seconds = float(block_seconds)
        self.block = max(256, int(self.sr * block_seconds))
        self.path = path
        self.gap_threshold = float(gap_threshold)
        self.max_gap_fill = float(max_gap_fill)
        self.gap_threshold_frames = int(self.gap_threshold * self.sr)
        self.max_gap_frames = int(self.max_gap_fill * self.sr)
        self.rt_sink = rt_sink

        self.q: "queue.Queue" = queue.Queue(maxsize=800)
        self.stop_evt = threading.Event()
        self.pause_evt = threading.Event()
        self.mute_evt = threading.Event()

        self.level = 0.0          # 当前块 RMS（0~1）
        self.frames_written = 0
        self.gaps: list[dict] = []
        self.pauses: list[dict] = []
        self.error: str | None = None
        self.dropped_blocks = 0
        self.capture_alive = False
        self.writer_alive = False
        self.silent_since: float | None = None
        self.t0: float | None = None       # 首块起点（perf_counter）
        self._pause_span: list[float] | None = None
        self.channels = 1
        self._cap = threading.Thread(target=self._capture, name=f"cap-{name}", daemon=True)
        self._wr = threading.Thread(target=self._write, name=f"wr-{name}", daemon=True)

    # ---- 生命周期
    def prepare(self):
        """先探测设备真实采样率/声道，避免采集线程里再改参数。"""
        with open_recorder(self.device, self.sr) as (_, rate, ch):
            pass
        if rate != self.sr:
            LOG.warning("[%s] 设备不支持 %d Hz，改用 %d Hz", self.name, self.sr, rate)
            self.sr = rate
            self.block = max(256, int(self.sr * self.block_seconds))
            self.gap_threshold_frames = int(self.gap_threshold * self.sr)
            self.max_gap_frames = int(self.max_gap_fill * self.sr)
        self.channels = ch
        return self

    def start(self):
        self.capture_alive = True
        self.writer_alive = True
        self._cap.start()
        self._wr.start()

    def stop(self, timeout=15.0):
        self.stop_evt.set()
        self._cap.join(timeout=5.0)
        if self._cap.is_alive():
            LOG.warning("[%s] 采集线程未在 5s 内退出（设备可能挂死），继续收尾", self.name)
        try:
            self.q.put(None, timeout=5.0)
        except queue.Full:
            pass
        self._wr.join(timeout=timeout)
        if self._wr.is_alive():
            LOG.warning("[%s] 写盘线程未在 %ss 内退出", self.name, timeout)
        self._close_pause_span()

    # ---- 采集
    def _capture(self):
        ensure_com()
        try:
            with self.device.recorder(samplerate=self.sr, channels=self.channels) as rec:
                while not self.stop_evt.is_set():
                    if not self.writer_alive:
                        break
                    data = rec.record(numframes=self.block)
                    t_end = time.perf_counter()
                    if data.ndim > 1:
                        data = data.mean(axis=1)
                    data = np.ascontiguousarray(data, dtype=np.float32)
                    try:
                        self.q.put((data, t_end), timeout=2.0)
                    except queue.Full:
                        self.dropped_blocks += 1
        except Exception as e:
            self.error = f"采集失败：{type(e).__name__}: {e}"
            LOG.error("[%s] %s", self.name, self.error)
        finally:
            self.capture_alive = False
            try:
                self.q.put(None, timeout=5.0)
            except queue.Full:
                pass

    # ---- 写盘（含对齐）
    def _write(self):
        part = self.path + ".part"
        wf = None
        try:
            wf = wave.open(part, "wb")
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sr)
            while True:
                item = self.q.get()
                if item is None:
                    break
                frames, t_end = item
                n = len(frames)
                if n == 0:
                    continue
                dur = n / self.sr
                t_start = t_end - dur
                if self.t0 is None:
                    self.t0 = t_start

                # 对齐：这一块"应该"从第几个采样开始
                expected = int(round((t_start - self.t0) * self.sr))
                deficit = expected - self.frames_written
                if deficit > self.gap_threshold_frames:
                    fill = min(deficit, self.max_gap_frames)
                    wf.writeframes(np.zeros(fill, dtype=np.int16).tobytes())
                    self.frames_written += fill
                    self.gaps.append({
                        "at_seconds": round(self.frames_written / self.sr, 3),
                        "filled_seconds": round(fill / self.sr, 3),
                    })
                    LOG.warning("[%s] 检测到 %.2fs 采集缺口，已在 %.2fs 处补静音",
                                self.name, fill / self.sr, self.frames_written / self.sr)

                if self.pause_evt.is_set():
                    pcm = np.zeros(n, dtype=np.int16)
                    self.level = 0.0
                    self._mark_pause(t_start)
                elif self.mute_evt.is_set():
                    self._close_pause_span()
                    pcm = np.zeros(n, dtype=np.int16)
                    self.level = 0.0
                else:
                    self._close_pause_span()
                    pcm = np.clip(frames * 32767.0, -32768, 32767).astype(np.int16)
                    self.level = float(np.sqrt(np.mean(frames.astype(np.float64) ** 2)))
                    if self.rt_sink is not None:
                        try:
                            self.rt_sink(self.name, frames, t_start - self.t0, self.sr)
                        except Exception as e:
                            LOG.warning("[%s] 实时转写投递失败：%s", self.name, e)

                wf.writeframes(pcm.tobytes())
                self.frames_written += n
        except Exception as e:
            self.error = f"写盘失败：{type(e).__name__}: {e}"
            LOG.error("[%s] %s", self.name, self.error)
        finally:
            if wf is not None:
                try:
                    wf.close()
                except Exception:
                    pass
            try:
                os.replace(part, self.path)
            except Exception as e:
                LOG.error("[%s] 重命名失败：%s", self.name, e)
            self.writer_alive = False

    # ---- 暂停区间记录
    def _mark_pause(self, t):
        if self._pause_span is None:
            self._pause_span = [t, t]
        else:
            self._pause_span[1] = t

    def _close_pause_span(self):
        if self._pause_span is not None and self.t0 is not None:
            self.pauses.append({
                "start_seconds": round(self._pause_span[0] - self.t0, 3),
                "end_seconds": round(self._pause_span[1] - self.t0, 3),
            })
        self._pause_span = None

    # ---- 信息
    def info(self) -> dict:
        return {
            "file": os.path.basename(self.path),
            "device": getattr(self.device, "name", "?"),
            "sample_rate": self.sr,
            "frames": self.frames_written,
            "seconds": round(self.frames_written / self.sr, 3) if self.sr else 0,
            "gaps": self.gaps,
            "pauses": self.pauses,
            "dropped_blocks": self.dropped_blocks,
            "error": self.error,
        }


# ------------------------------------------------------------------ 录音会话

class Recorder:
    def __init__(self, cfg, session_dir, sys_dev=None, mic_dev=None, realtime=None):
        self.cfg = cfg
        self.session_dir = session_dir
        a = cfg.get("audio", {})
        self.sr = int(a.get("sample_rate", 48000))
        self.block_seconds = float(a.get("block_seconds", 0.1))
        self.gap_threshold = float(a.get("gap_threshold_seconds", 0.05))
        self.max_gap_fill = float(a.get("max_gap_fill_seconds", 30.0))
        self.realtime = realtime
        self.tracks: dict[str, Track] = {}
        self.started_wall: float | None = None
        self.ended_wall: float | None = None
        self.rt_file = os.path.join(session_dir, "realtime.jsonl")

        os.makedirs(session_dir, exist_ok=True)
        sink = realtime.feed if realtime is not None else None
        if sys_dev is not None:
            self.tracks["sys"] = Track(
                "sys", _dev_obj(sys_dev), self.sr, self.block_seconds,
                os.path.join(session_dir, "sys.wav"),
                self.gap_threshold, self.max_gap_fill, sink)
        if mic_dev is not None:
            self.tracks["mic"] = Track(
                "mic", _dev_obj(mic_dev), self.sr, self.block_seconds,
                os.path.join(session_dir, "mic.wav"),
                self.gap_threshold, self.max_gap_fill, sink)

    def start(self):
        self.started_wall = time.time()
        for t in self.tracks.values():
            t.prepare()
        for t in self.tracks.values():
            t.start()
        self._dump_session(final=False)
        LOG.info("开始录音 -> %s", self.session_dir)

    def stop(self):
        for t in self.tracks.values():
            t.stop()
        self.ended_wall = time.time()
        self._dump_session(final=True)
        LOG.info("录音结束")

    def set_pause(self, paused: bool):
        for t in self.tracks.values():
            t.pause_evt.set() if paused else t.pause_evt.clear()

    def set_mute(self, track_name: str, muted: bool):
        t = self.tracks.get(track_name)
        if t is not None:
            t.mute_evt.set() if muted else t.mute_evt.clear()

    def is_muted(self, track_name: str) -> bool:
        t = self.tracks.get(track_name)
        return bool(t and t.mute_evt.is_set())

    def paused(self) -> bool:
        return any(t.pause_evt.is_set() for t in self.tracks.values())

    def elapsed(self) -> float:
        if self.started_wall is None:
            return 0.0
        end = self.ended_wall or time.time()
        return end - self.started_wall

    def alive(self) -> bool:
        return any(t.capture_alive and t.writer_alive for t in self.tracks.values())

    def errors(self) -> list[str]:
        return [f"{n}: {t.error}" for n, t in self.tracks.items() if t.error]

    def _dump_session(self, final: bool):
        path = os.path.join(self.session_dir, "session.json")
        data = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                pass
        data.update({
            "session_dir": self.session_dir,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started_wall or time.time())),
            "ended_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                      time.localtime(self.ended_wall)) if final and self.ended_wall else None,
            "final": final,
            "realtime_transcript": os.path.basename(self.rt_file),
            "tracks": {n: t.info() for n, t in self.tracks.items()},
        })
        tmp = os.path.join(self.session_dir, "session.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


# ------------------------------------------------------------------ 图形界面

class LevelProbe(threading.Thread):
    """持续读取某一路设备的音量，让用户在录音前就能判断设备选对没有。"""

    def __init__(self, device, sr: int = 48000):
        super().__init__(daemon=True)
        self.device = device
        self.sr = sr
        self.level = 0.0
        self.peak = 0.0
        self.error: str | None = None
        self.stop_evt = threading.Event()
        self._lock = threading.Lock()

    def run(self):
        try:
            with open_recorder(self.device, self.sr) as (rec, rate, _):
                while not self.stop_evt.is_set():
                    data = rec.record(numframes=rate // 10)
                    x = np.asarray(data, dtype=np.float32)
                    if x.ndim > 1:
                        x = x.mean(axis=1)
                    with self._lock:
                        self.level = float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0
                        self.peak = float(np.max(np.abs(x))) if len(x) else 0.0
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"

    def stop(self):
        self.stop_evt.set()

    def snapshot(self) -> tuple[float, float]:
        with self._lock:
            return self.level, self.peak


def play_test_speech():
    """播放一段真实人声到系统默认输出，用来验证"系统声音"这一路抓得对不对。"""
    ensure_com()
    import soundcard as sc
    from common import read_wav_float, resample

    paths = [
        os.path.join(BASE_DIR, "models", "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
                     "test_wavs", "zh.wav"),
    ]
    path = next((p for p in paths if os.path.exists(p)), None)
    sp = sc.default_speaker()
    rate = int(getattr(sp, "samplerate", 0) or 48000)
    ch = int(getattr(sp, "channels", 0) or 2)
    if path:
        x, s = read_wav_float(path)
        x = resample(x, s, rate)
    else:
        # 没有样本文件就退化成 1kHz 测试音
        t = np.arange(int(rate * 2.0)) / rate
        x = (0.2 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
    data = np.column_stack([x] * ch) if ch > 1 else x.reshape(-1, 1)
    sp.play(data, rate)
    return path is not None


def gui_select_devices(root, loopbacks, mics, sys_default, mic_default):
    """设备选择对话框，返回 (sys_dev, mic_dev)；取消返回 None。"""
    import tkinter as tk
    from tkinter import messagebox, ttk

    win = tk.Toplevel(root)
    win.title("选择录音设备")
    win.attributes("-topmost", True)
    win.resizable(False, False)

    result = {"value": None}
    probes: dict[str, LevelProbe | None] = {"sys": None, "mic": None}

    def stop_probe(kind):
        p = probes.get(kind)
        if p is not None:
            p.stop()
            probes[kind] = None

    def start_probe(kind, devices, var):
        stop_probe(kind)
        name = var.get()
        dev = next((d for d in devices if d["name"] == name), None)
        if dev is None:
            return
        p = LevelProbe(dev["obj"])
        p.start()
        probes[kind] = p

    def row(label, devices, var, kind):
        f = tk.Frame(win)
        f.pack(fill=tk.X, padx=14, pady=(10, 0))
        tk.Label(f, text=label, font=("Microsoft YaHei", 9)).pack(anchor="w")
        names = ["（不录）"] + [d["name"] for d in devices]
        cb = ttk.Combobox(f, textvariable=var, values=names, state="readonly", width=48)
        cb.pack(side=tk.LEFT, fill=tk.X, expand=True)
        bar = ttk.Progressbar(f, maximum=100, length=120)
        bar.pack(side=tk.RIGHT, padx=(8, 0))
        val = tk.Label(f, text="--", width=9, anchor="w", font=("Consolas", 9))
        val.pack(side=tk.RIGHT, padx=(6, 0))
        cb.bind("<<ComboboxSelected>>",
                lambda _e, k=kind, ds=devices, v=var: start_probe(k, ds, v))
        return bar, val

    sys_names = ["（不录）"] + [d["name"] for d in loopbacks]
    sys_var = tk.StringVar(value=sys_default["name"] if sys_default else "（不录）")
    mic_names = ["（不录）"] + [d["name"] for d in mics]
    mic_var = tk.StringVar(value=mic_default["name"] if mic_default else "（不录）")

    sys_bar, sys_val = row("系统声音（远端 / 会议软件）", loopbacks, sys_var, "sys")
    mic_bar, mic_val = row("麦克风（本地）", mics, mic_var, "mic")

    hint = tk.Label(
        win,
        text="对着麦克风说话，麦克风电平应有反应；\n"
             "点【播放测试语音】后，系统声音电平应有反应（没有则选错了输出设备）。",
        font=("Microsoft YaHei", 9), fg="#555555", justify="left")
    hint.pack(anchor="w", padx=14, pady=(10, 0))

    def on_play():
        hint.config(text="正在播放测试语音…", fg="#2c6e49")
        def run():
            try:
                play_test_speech()
            finally:
                win.after(0, lambda: hint.config(
                    text="对着麦克风说话，麦克风电平应有反应；\n"
                         "点【播放测试语音】后，系统声音电平应有反应（没有则选错了输出设备）。",
                    fg="#555555"))
        threading.Thread(target=run, daemon=True).start()

    btns = tk.Frame(win)
    btns.pack(pady=10)
    tk.Button(btns, text="播放测试语音", width=14, command=on_play).pack(side=tk.LEFT, padx=6)

    def db_to_pct(level):
        if level <= 0:
            return 0
        return max(0, min(100, (20 * np.log10(max(level, 1e-6)) + 60) / 60 * 100))

    def tick():
        for kind, bar, val in (("sys", sys_bar, sys_val), ("mic", mic_bar, mic_val)):
            p = probes.get(kind)
            if p is None:
                bar["value"] = 0
                val.config(text="--")
                continue
            level, peak = p.snapshot()
            bar["value"] = db_to_pct(level)
            if p.error:
                val.config(text="打不开")
            elif level <= 0:
                val.config(text="静音")
            else:
                val.config(text=f"{20 * np.log10(max(level, 1e-6)):+.0f}dB")
        win.after(120, tick)

    start_probe("sys", loopbacks, sys_var)
    start_probe("mic", mics, mic_var)
    win.after(120, tick)

    def cleanup():
        for kind in ("sys", "mic"):
            p = probes.get(kind)
            if p is not None:
                p.stop()
        for kind in ("sys", "mic"):
            p = probes.get(kind)
            if p is not None:
                p.join(timeout=2.0)

    def ok():
        s = next((d for d in loopbacks if d["name"] == sys_var.get()), None)
        m = next((d for d in mics if d["name"] == mic_var.get()), None)
        if s is None and m is None:
            messagebox.showerror("设备错误", "至少要选择一路设备。")
            return
        cleanup()
        result["value"] = (s, m)
        win.destroy()

    def cancel():
        cleanup()
        win.destroy()

    f = tk.Frame(win)
    f.pack(pady=(0, 14))
    tk.Button(f, text="确定", width=12, command=ok).pack(side=tk.LEFT, padx=8)
    tk.Button(f, text="取消", width=12, command=cancel).pack(side=tk.LEFT, padx=8)
    win.protocol("WM_DELETE_WINDOW", cancel)
    win.grab_set()
    root.wait_window(win)
    return result["value"]


def show_results_window(root, cfg, session_dir):
    """录完之后的处理窗口：后台跑识别+总结，完成后在标签页里直接看结果。"""
    import tkinter as tk
    from tkinter import ttk

    win = tk.Toplevel(root)
    win.title("会议文字稿与总结")
    win.geometry("980x700")
    win.attributes("-topmost", True)

    status = tk.Label(win, text="正在处理…", font=("Microsoft YaHei", 10), anchor="w",
                      justify="left")
    status.pack(fill=tk.X, padx=14, pady=(12, 4))
    bar = ttk.Progressbar(win, mode="indeterminate")
    bar.pack(fill=tk.X, padx=14)
    bar.start(12)

    nb = ttk.Notebook(win)
    texts: dict[str, tk.Text] = {}
    for name in ("会议纪要", "文字稿"):
        frame = tk.Frame(nb)
        txt = tk.Text(frame, wrap=tk.WORD, font=("Microsoft YaHei", 10), padx=12, pady=10)
        sb = ttk.Scrollbar(frame, command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        nb.add(frame, text=name)
        texts[name] = txt

    footer = tk.Frame(win)
    footer.pack(fill=tk.X, padx=12, pady=8)
    btn_open = tk.Button(footer, text="打开文件夹", width=12, state=tk.DISABLED)
    btn_open.pack(side=tk.LEFT, padx=6)
    btn_copy = tk.Button(footer, text="复制纪要", width=12, state=tk.DISABLED)
    btn_copy.pack(side=tk.LEFT, padx=6)
    tk.Button(footer, text="关闭", width=12, command=win.destroy).pack(side=tk.RIGHT, padx=6)

    state = {"result": None}

    def open_folder():
        try:
            open_path_in_os(session_dir)
        except Exception as e:
            LOG.warning("打开文件夹失败：%s", e)

    def copy_summary():
        res = state["result"]
        if not res:
            return
        root.clipboard_clear()
        root.clipboard_append(res.get("summary") or "")
        status.config(text="纪要已复制到剪贴板")

    btn_open.config(command=open_folder)
    btn_copy.config(command=copy_summary)

    q: "queue.Queue" = queue.Queue()

    def worker():
        try:
            import transcribe
            res = transcribe.process_session(cfg, session_dir,
                                             progress=lambda m: q.put(("p", m)))
            q.put(("done", res))
        except Exception as e:
            q.put(("err", f"{type(e).__name__}: {e}"))

    def show_result(res: dict):
        state["result"] = res
        bar.stop()
        bar.pack_forget()
        nb.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)

        summary = res.get("summary") or ""
        if not summary:
            summary = res.get("summary_error") or "（没有生成纪要）"
        texts["会议纪要"].insert(tk.END, markdown_to_plain(summary))
        try:
            with open(res["transcript_path"], "r", encoding="utf-8") as f:
                texts["文字稿"].insert(tk.END, markdown_to_plain(f.read()))
        except Exception as e:
            texts["文字稿"].insert(tk.END, f"（读取文字稿失败：{e}）")

        n = len(res.get("utterances", []))
        status.config(text=f"完成：{n} 条发言 · {res['session_dir']}")
        btn_open.config(state=tk.NORMAL)
        btn_copy.config(state=tk.NORMAL)

    def poll():
        while True:
            try:
                kind, payload = q.get_nowait()
            except queue.Empty:
                break
            if kind == "p":
                status.config(text=payload)
            elif kind == "done":
                show_result(payload)
                return
            elif kind == "err":
                bar.stop()
                bar.pack_forget()
                nb.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)
                msg = str(payload)
                if "没有识别到任何语音内容" in msg:
                    msg = "没有识别到任何语音内容。\n\n" \
                          "可能整段都是静音（没放声音 / 麦克风静音键关了），\n" \
                          "或者选错了设备。可以重录一次，或先用 --mix 生成混音试听。"
                    status.config(text="没有识别到语音内容")
                else:
                    status.config(text=f"处理失败：{msg}")
                texts["会议纪要"].insert(tk.END, msg)
                btn_open.config(state=tk.NORMAL)
                return
        win.after(250, poll)

    threading.Thread(target=worker, daemon=True).start()
    win.after(250, poll)
    root.wait_window(win)


def gui_run(cfg, loopbacks, mics, sys_dev, mic_dev, realtime_enabled):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)

    chosen = gui_select_devices(root, loopbacks, mics, sys_dev, mic_dev)
    if not chosen:
        root.destroy()
        return 1
    sys_dev, mic_dev = chosen

    base_out = resolve_path(cfg.get("audio", {}).get("output_dir", "recordings"))
    os.makedirs(base_out, exist_ok=True)
    out_dir = filedialog.askdirectory(title="选择录音保存文件夹", initialdir=base_out)
    if not out_dir:
        root.destroy()
        return 1
    session_dir = os.path.join(out_dir, time.strftime("meeting_%Y%m%d_%H%M%S"))

    msg = (f"设备就绪\n\n系统声音：{sys_dev['name'] if sys_dev else '（不录）'}"
           f"\n麦克风：{mic_dev['name'] if mic_dev else '（不录）'}"
           f"\n保存到：{session_dir}"
           f"\n实时转写：{'开启' if realtime_enabled else '关闭'}"
           f"\n\n点【确定】开始录音。")
    if not messagebox.askokcancel("开始录音", msg):
        root.destroy()
        return 1

    rt = None
    if realtime_enabled:
        try:
            from realtime import RealtimeTranscriber
            rt = RealtimeTranscriber(cfg, os.path.join(session_dir, "realtime.jsonl"))
        except Exception as e:
            LOG.error("实时转写初始化失败：%s", e)
            messagebox.showwarning("实时转写不可用", f"实时转写初始化失败，录音照常进行：\n{e}")
            rt = None

    os.makedirs(session_dir, exist_ok=True)
    rec = Recorder(cfg, session_dir, sys_dev, mic_dev, rt)
    if rt is not None:
        rt.start()

    win = tk.Toplevel(root)
    win.title("录音控制")
    win.geometry("460x420" if rt else "460x200")
    win.attributes("-topmost", True)
    win.resizable(False, False)

    time_label = tk.Label(win, text="00:00:00", font=("Consolas", 20))
    time_label.pack(pady=(10, 2))
    status = tk.Label(win, text="正在录音", font=("Microsoft YaHei", 10), fg="#c0392b")
    status.pack()

    def level_row(text):
        f = tk.Frame(win)
        f.pack(fill=tk.X, padx=16, pady=3)
        tk.Label(f, text=text, width=8, anchor="w").pack(side=tk.LEFT)
        bar = ttk.Progressbar(f, maximum=100, length=300)
        bar.pack(side=tk.LEFT, fill=tk.X, expand=True)
        return bar

    bars = {"sys": level_row("系统声音"), "mic": level_row("麦克风")}
    err_label = tk.Label(win, text="", fg="#c0392b", wraplength=420, font=("Microsoft YaHei", 9))
    err_label.pack(pady=4)

    text = None
    if rt is not None:
        tk.Label(win, text="实时转写（预览，会后自动精修）", font=("Microsoft YaHei", 9)).pack(pady=(6, 0))
        box = tk.Frame(win)
        box.pack(fill=tk.BOTH, expand=True, padx=12, pady=4)
        text = tk.Text(box, height=10, wrap=tk.WORD, font=("Microsoft YaHei", 9))
        sb = ttk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=sb.set)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        text.insert(tk.END, "（模型加载中，首次约需十几秒…）\n")
        text.configure(state=tk.DISABLED)

    btn_frame = tk.Frame(win)
    btn_frame.pack(pady=10)

    def toggle_pause():
        if rec.paused():
            rec.set_pause(False)
            btn_pause.config(text="暂停")
            status.config(text="正在录音", fg="#c0392b")
        else:
            rec.set_pause(True)
            btn_pause.config(text="继续")
            status.config(text="已暂停（该时段不计入文字稿）", fg="#e67e22")

    def finish():
        rec.stop()
        if rt is not None:
            rt.stop()
        win.destroy()

    btn_pause = tk.Button(btn_frame, text="暂停", width=12, command=toggle_pause)
    btn_pause.pack(side=tk.LEFT, padx=10)
    tk.Button(btn_frame, text="结束录音", width=12, command=finish).pack(side=tk.LEFT, padx=10)
    win.protocol("WM_DELETE_WINDOW", finish)

    def db_to_pct(level):
        import math
        if level <= 0:
            return 0
        db = 20 * math.log10(max(level, 1e-6))
        return max(0, min(100, (db + 60) / 60 * 100))

    def tick():
        time_label.config(text=fmt_ts(rec.elapsed()))
        for name, bar in bars.items():
            t = rec.tracks.get(name)
            bar["value"] = db_to_pct(t.level) if t else 0
        errs = rec.errors()
        if errs:
            err_label.config(text="⚠ " + "；".join(errs))
        else:
            # 麦克风长时间没拾到声音 → 大概率是选错设备或麦克风被静音
            mic_t = rec.tracks.get("mic")
            if mic_t and not mic_t.pause_evt.is_set() and rec.elapsed() > 6:
                if mic_t.level <= 0.0:
                    if mic_t.silent_since is None:
                        mic_t.silent_since = time.time()
                    elif time.time() - mic_t.silent_since > 8:
                        err_label.config(text="⚠ 麦克风一直没拾到声音："
                                              "可能选错了设备，或耳机麦克风被静音/没插好")
                else:
                    mic_t.silent_since = None
            elif mic_t:
                mic_t.silent_since = None
        if text is not None and rt is not None:
            for item in rt.drain_ui():
                if item.get("type") == "status":
                    text.configure(state=tk.NORMAL)
                    text.delete("1.0", tk.END)
                    text.insert(tk.END, item["text"] + "\n")
                    text.configure(state=tk.DISABLED)
                elif item.get("type") == "text":
                    text.configure(state=tk.NORMAL)
                    text.insert(tk.END, f"[{item['speaker']}] {item['text']}\n")
                    text.see(tk.END)
                    text.configure(state=tk.DISABLED)
        if not rec.alive() and rec.elapsed() > 1.0:
            err_label.config(text="⚠ 所有采集线程已停止，自动结束。")
            finish()
            return
        win.after(150, tick)

    rec.start()
    win.after(150, tick)
    root.wait_window(win)

    info = {n: t.info() for n, t in rec.tracks.items()}
    lines = [f"录音已保存到：\n{session_dir}\n"]
    for n, i in info.items():
        lines.append(f"{n}: {i['seconds']:.1f}s  设备={i['device']}"
                     + (f"  补静音 {len(i['gaps'])} 处" if i["gaps"] else "")
                     + (f"  ⚠ {i['error']}" if i["error"] else ""))
    if messagebox.askyesno("录音完成", "\n".join(lines) + "\n\n现在生成文字稿和总结吗？"):
        try:
            show_results_window(root, cfg, session_dir)
        except Exception as e:
            LOG.error("生成文字稿失败：%s", e)
            messagebox.showerror("生成失败", str(e))
    root.destroy()
    return 0


# ------------------------------------------------------------------ 入口

def main() -> int:
    ap = argparse.ArgumentParser(description="双轨录音（系统声音 + 麦克风）")
    ap.add_argument("--headless", action="store_true", help="无界面模式")
    ap.add_argument("--duration", type=float, default=10.0, help="无界面模式录音秒数")
    ap.add_argument("--out", default=None, help="输出目录（默认 config 的 audio.output_dir）")
    ap.add_argument("--name", default=None, help="会话目录名（默认时间戳）")
    ap.add_argument("--sys-device", default=None, help="系统声音设备名或 id 片段")
    ap.add_argument("--mic-device", default=None, help="麦克风设备名或 id 片段")
    ap.add_argument("--no-sys", action="store_true")
    ap.add_argument("--no-mic", action="store_true")
    ap.add_argument("--no-realtime", action="store_true", help="关闭实时转写")
    args = ap.parse_args()

    cfg = load_config()
    loopbacks, mics = list_devices()
    if not loopbacks and not mics:
        LOG.error("没有找到任何音频设备。")
        return 2

    sys_dev = mic_dev = None
    if not args.no_sys:
        sys_dev = find_device(loopbacks, args.sys_device) if args.sys_device else pick_default(loopbacks, "speaker")
    if not args.no_mic:
        mic_dev = find_device(mics, args.mic_device) if args.mic_device else pick_default(mics, "microphone")
    if args.sys_device and sys_dev is None:
        LOG.error("找不到指定的系统声音设备：%s", args.sys_device)
        return 2
    if args.mic_device and mic_dev is None:
        LOG.error("找不到指定的麦克风设备：%s", args.mic_device)
        return 2
    if sys_dev is None and mic_dev is None:
        LOG.error("没有可用设备。")
        return 2

    LOG.info("系统声音：%s", sys_dev["name"] if sys_dev else "（不录）")
    LOG.info("麦克风  ：%s", mic_dev["name"] if mic_dev else "（不录）")

    rt_enabled = bool(cfg.get("realtime", {}).get("enabled", True)) and not args.no_realtime

    if args.headless:
        base_out = args.out or resolve_path(cfg.get("audio", {}).get("output_dir", "recordings"))
        session_dir = os.path.join(base_out, args.name or time.strftime("meeting_%Y%m%d_%H%M%S"))
        os.makedirs(session_dir, exist_ok=True)
        rt = None
        if rt_enabled:
            try:
                from realtime import RealtimeTranscriber
                rt = RealtimeTranscriber(cfg, os.path.join(session_dir, "realtime.jsonl"))
                rt.start()
            except Exception as e:
                LOG.error("实时转写初始化失败：%s", e)
                rt = None
        rec = Recorder(cfg, session_dir, sys_dev, mic_dev, rt)
        rec.start()
        try:
            end = time.time() + args.duration
            while time.time() < end and rec.alive():
                time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        rec.stop()
        if rt is not None:
            rt.stop()
        for n, t in rec.tracks.items():
            i = t.info()
            LOG.info("%s: %.2fs  丢块=%d  补静音=%d  %s",
                     n, i["seconds"], i["dropped_blocks"], len(i["gaps"]), i["error"] or "")
        LOG.info("输出目录：%s", session_dir)
        return 1 if rec.errors() else 0

    return gui_run(cfg, loopbacks, mics, sys_dev, mic_dev, rt_enabled)


if __name__ == "__main__":
    sys.exit(main())
