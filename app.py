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

# 页面 <title>，也是 Edge 应用窗口的标题
APP_TITLE = "Meeting Copilot"


def find_app_window(title: str = APP_TITLE) -> int:
    """找到已经打开的界面窗口（Windows Edge app 窗口），没有或非 Windows 返回 0。"""
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value == title:
                found.append(int(hwnd))
                return False
        return True

    try:
        user32.EnumWindows(cb, 0)
    except Exception:
        return 0
    return found[0] if found else 0


def bring_to_front(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    user32 = ctypes.windll.user32
    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def find_browser() -> str | None:
    if sys.platform == "win32":
        cands = [
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
        ]
        names = ("msedge", "chrome", "chromium")
    elif sys.platform == "darwin":
        cands = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            os.path.expanduser("~/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
        names = ("google-chrome", "chromium", "msedge")
    else:
        cands = []
        names = ("google-chrome", "microsoft-edge", "chromium", "chromium-browser")

    for p in cands:
        if p and os.path.isfile(p):
            return p
    for name in names:
        p = shutil.which(name)
        if p:
            return p
    return None


def screen_dip() -> tuple[int, int]:
    """主屏在缩放下的逻辑像素（浏览器 --window-size 使用逻辑像素）。"""
    if sys.platform == "win32":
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

    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["osascript", "-e", 'tell application "Finder" to get bounds of window of desktop'],
                stderr=subprocess.DEVNULL,
                timeout=2,
                text=True,
            ).strip()
            parts = [int(x.strip()) for x in out.split(",")]
            if len(parts) == 4 and parts[2] > 600 and parts[3] > 400:
                return parts[2], parts[3]
        except Exception:
            pass
    return 1440, 900


def open_window(url: str, width: int = 1560, height: int = 980) -> bool:
    exe = find_browser()
    if not exe:
        LOG.warning("没找到 Chrome/Edge，改用默认浏览器打开")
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
        "--autoplay-policy=no-user-gesture-required",
    ]
    if "edge" in os.path.basename(exe).lower():
        # 关掉 Edge 的首启引导/同步询问/侧边栏，不然会挡住界面
        args.append(
            "--disable-features=Translate,MediaRouter,msEdgeFirstRunExperience,msEdgeSync,"
            "msEdgeSidebarV2,msEdgeShoppingAssistant,EdgeSync"
        )
    try:
        subprocess.Popen(args, close_fds=True)
        LOG.info("窗口尺寸 %dx%d（屏幕 %dx%d）", w, h, sw, sh)
    except Exception as e:
        LOG.warning("打开窗口失败（%s），改用默认浏览器", e)
        webbrowser.open(url)
        return False

    if sys.platform != "win32":
        return True

    # Windows 下等窗口真的出来。Edge 有时会被上次残留的进程卡住，只起进程不弹窗口。
    for _ in range(24):
        time.sleep(0.5)
        hwnd = find_app_window()
        if hwnd:
            return True
    LOG.warning("Edge 启动了但界面窗口没有出现（可能是上次残留的 Edge 进程挡住了）")
    show_hint(
        "The Meeting Copilot window did not open.\n\n"
        "A leftover Edge process from a previous run is probably holding the window.\n"
        "Close all Edge windows, then double-click run_app.bat again."
    )
    return False


def show_hint(text: str) -> None:
    """没有控制台时，用系统弹窗提示。"""
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.user32.MessageBoxW(None, text, APP_TITLE, 0x40)
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            safe = text.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen(
                ["osascript", "-e", f'display dialog "{safe}" with title "{APP_TITLE}" buttons {{"OK"}}'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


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


def wait_for_quit(httpd):
    confirm_until = 0
    while True:
        try:
            if httpd.quit_requested.wait(1):
                return
        except KeyboardInterrupt:
            result = httpd.request_quit(time.monotonic() < confirm_until, console=True)
            if result["confirmation_required"]:
                LOG.warning("录音或后台处理尚未完成。5 秒内再按一次 Ctrl+C 将保存录音并中断后台任务。")
                confirm_until = time.monotonic() + 5


def main() -> int:
    ap = argparse.ArgumentParser(description="会议实时转写（图形界面）")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-window", action="store_true", help="只起服务，不弹窗口")
    ap.add_argument("--width", type=int, default=1560)
    ap.add_argument("--height", type=int, default=980)
    args = ap.parse_args()

    # Windows 重复打开界面时，避免再启动一套录音服务和知识库后台任务。
    if not args.no_window and (existing := find_app_window()):
        bring_to_front(existing)
        LOG.info("界面窗口已经开着，已置于前台")
        return 0

    import server

    port = server.free_port(args.port)
    httpd = server.serve(port)
    url = f"http://127.0.0.1:{port}"
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()
    LOG.info("服务已启动：%s", url)

    try:
        if not wait_ready(url):
            LOG.error("服务没有正常响应，请检查 config.json 和依赖")
            return 1
        if args.no_window:
            LOG.info("无窗口模式，Ctrl+C 退出")
        else:
            open_window(url, args.width, args.height)
            LOG.info("关闭浏览器后后台服务继续运行。点 Quit 或按 Ctrl+C 退出。")
        wait_for_quit(httpd)
        return 0
    finally:
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    sys.exit(main())
