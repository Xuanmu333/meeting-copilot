# -*- coding: utf-8 -*-
"""程序入口：起本地服务，然后弹出一个独立的图形界面窗口。

窗口用 Edge/Chrome 的 --app 模式打开（没有地址栏、没有标签页，像原生程序）。
找不到浏览器就退回系统默认浏览器。

用法：
    python app.py                 # 图形界面
    python app.py --no-window     # 只起服务（调试用）
    python app.py --port 8765
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from common import BASE_DIR, get_logger

LOG = get_logger("app")


def find_browser() -> str | None:
    cands = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for p in cands:
        if p and os.path.isfile(p):
            return p
    for name in ("msedge", "chrome", "chromium"):
        p = shutil.which(name)
        if p:
            return p
    return None


def screen_dip() -> tuple[int, int]:
    """主屏在 125%/150% 缩放下的逻辑像素（Edge 的 --window-size 用的是逻辑像素）。"""
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    try:
        w = int(ctypes.windll.user32.GetSystemMetrics(0))
        h = int(ctypes.windll.user32.GetSystemMetrics(1))
    except Exception:
        return 1440, 900
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        scale = dpi / 96.0 if dpi else 1.0
    except Exception:
        try:
            scale = ctypes.windll.shcore.GetScaleFactorForDevice(0) / 100.0 or 1.0
        except Exception:
            scale = 1.0
    return int(w / scale), int(h / scale)


def open_window(url: str, width: int = 1560, height: int = 980) -> bool:
    exe = find_browser()
    if not exe:
        LOG.warning("没找到 Edge/Chrome，改用默认浏览器打开")
        webbrowser.open(url)
        return False
    sw, sh = screen_dip()
    w = max(1024, min(width, sw - 60))
    h = max(680, min(height, sh - 110))
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 3)
    profile = os.path.join(BASE_DIR, ".window-profile")
    os.makedirs(profile, exist_ok=True)
    args = [
        exe,
        f"--app={url}",
        f"--window-size={w},{h}",
        f"--window-position={x},{y}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-service-autorun",
        "--disable-sync",
        "--disable-session-crashed-bubble",
        "--disable-infobars",
        "--disable-search-engine-choice-screen",
        # 关掉 Edge 的首启引导/同步询问/侧边栏，不然会挡住界面
        "--disable-features=Translate,MediaRouter,msEdgeFirstRunExperience,msEdgeSync,"
        "msEdgeSidebarV2,msEdgeShoppingAssistant,EdgeSync",
        "--autoplay-policy=no-user-gesture-required",
    ]
    try:
        subprocess.Popen(args, close_fds=True)
        LOG.info("窗口尺寸 %dx%d（屏幕 %dx%d）", w, h, sw, sh)
        return True
    except Exception as e:
        LOG.warning("打开窗口失败（%s），改用默认浏览器", e)
        webbrowser.open(url)
        return False


def wait_ready(url: str, timeout: float = 20.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(url + "/api/bootstrap", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.3)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="会议实时转写（图形界面）")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-window", action="store_true", help="只起服务，不弹窗口")
    ap.add_argument("--width", type=int, default=1560)
    ap.add_argument("--height", type=int, default=980)
    args = ap.parse_args()

    import server

    port = server.free_port(args.port)
    httpd = server.serve(port)
    url = f"http://127.0.0.1:{port}"
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()
    LOG.info("服务已启动：%s", url)

    if not wait_ready(url):
        LOG.error("服务没有正常响应，请检查 config.json 和依赖")
        return 1

    if args.no_window:
        LOG.info("无窗口模式，Ctrl+C 退出")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    open_window(url, args.width, args.height)
    LOG.info("界面已打开，关闭本窗口或点右上角退出即可结束")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
