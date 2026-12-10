# -*- coding: utf-8 -*-
"""一次性准备模型：按 config.json 里实际使用的引擎下载对应模型。

    python setup_models.py            # 下载缺失模型
    python setup_models.py --check    # 只检查，不下载

默认（asr.backend = sensevoice）只需要：
    * SenseVoice 识别模型（约 1 GB 压缩包，含 fp32 + int8）
    * 说话人分割模型 + 声纹模型（几十 MB）
只有把 backend 改成 whisper / paraformer 时才会下载对应模型。
"""
from __future__ import annotations

import argparse
import os
import sys
import tarfile
import urllib.request

from common import BASE_DIR, load_config, resolve_path

RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEG_URL = f"{RELEASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
EMB_URL = (f"{RELEASE}/speaker-recongition-models/"
           "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx")
SENSEVOICE_URL = (f"{RELEASE}/asr-models/"
                  "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2")
PARAFORMER_URL = f"{RELEASE}/asr-models/sherpa-onnx-paraformer-zh-2023-09-14.tar.bz2"


def _opener(proxy: str | None):
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def _download(url: str, dest: str, proxy: str | None) -> None:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    op = _opener(proxy)
    print(f"  下载 {url}\n    -> {dest}")
    with op.open(url, timeout=180) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                pct = done * 100 // total
                print(f"\r    {pct:3d}%  {done / 1e6:7.1f} MB", end="", flush=True)
    print()
    os.replace(tmp, dest)


def _extract_tar(tar_path: str, root: str) -> None:
    print("  解压中...")
    with tarfile.open(tar_path, "r:bz2") as tf:
        tf.extractall(root)


def _flatten_model(root: str, seg_path: str) -> None:
    """压缩包里常多一层同名目录，把 model.onnx 挪到配置期望的位置。"""
    import shutil

    if os.path.exists(seg_path):
        return
    target = os.path.dirname(seg_path)
    for dirpath, _dirs, files in os.walk(root):
        if "model.onnx" in files:
            for f in files:
                src = os.path.join(dirpath, f)
                dst = os.path.join(target, f)
                if not os.path.exists(dst):
                    shutil.move(src, dst)
            break
    for dirpath, _dirs, _files in os.walk(root, topdown=False):
        if dirpath == target:
            continue
        try:
            if not os.listdir(dirpath):
                os.rmdir(dirpath)
        except OSError:
            pass


def _report(ok: bool, label: str, path: str) -> bool:
    exists = os.path.exists(path)
    print(f"[{'OK' if exists else '缺失'}] {label}: {path}")
    return ok and exists


def ensure_speakers(cfg: dict, proxy: str | None, check_only: bool) -> bool:
    ok = True
    seg = resolve_path(cfg["diarization"]["segmentation_model"])
    emb = resolve_path(cfg["diarization"]["embedding_model"])

    if not os.path.exists(seg) and not check_only:
        tar_path = os.path.join(os.path.dirname(seg), "seg.tar.bz2")
        _download(SEG_URL, tar_path, proxy)
        _extract_tar(tar_path, os.path.dirname(seg))
        _flatten_model(os.path.dirname(seg), seg)
    ok = _report(ok, "说话人分割模型", seg)

    if not os.path.exists(emb) and not check_only:
        _download(EMB_URL, emb, proxy)
    ok = _report(ok, "声纹模型", emb)
    return ok


def ensure_sensevoice(cfg: dict, proxy: str | None, check_only: bool) -> bool:
    asr = cfg["asr"]
    model = resolve_path(asr.get("sensevoice_model", ""))
    tokens = resolve_path(asr.get("sensevoice_tokens", ""))
    if not os.path.exists(model) and not check_only:
        root = os.path.dirname(model)
        os.makedirs(root, exist_ok=True)
        tar_path = os.path.join(root, "sensevoice.tar.bz2")
        _download(SENSEVOICE_URL, tar_path, proxy)
        _extract_tar(tar_path, os.path.dirname(root))
    return _report(True, "SenseVoice 模型", model) and _report(True, "SenseVoice 词表", tokens)


def ensure_paraformer(cfg: dict, proxy: str | None, check_only: bool) -> bool:
    asr = cfg["asr"]
    model = resolve_path(asr.get("paraformer_model", ""))
    tokens = resolve_path(asr.get("paraformer_tokens", ""))
    if not os.path.exists(model) and not check_only:
        root = os.path.dirname(model)
        os.makedirs(root, exist_ok=True)
        tar_path = os.path.join(root, "paraformer.tar.bz2")
        _download(PARAFORMER_URL, tar_path, proxy)
        _extract_tar(tar_path, os.path.dirname(root))
    return _report(True, "Paraformer 模型", model) and _report(True, "Paraformer 词表", tokens)


def ensure_whisper(cfg: dict, check_only: bool) -> bool:
    asr = cfg["asr"]
    root = resolve_path(asr.get("download_root", "models/whisper"))
    name = asr.get("model", "large-v3-turbo")
    if check_only:
        found = False
        for dirpath, _dirs, files in os.walk(root) if os.path.isdir(root) else []:
            if "model.bin" in files and name.split("-")[0] in dirpath.lower():
                found = True
                break
        print(f"[{'OK' if found else '缺失'}] Whisper 模型: {name} ({root})")
        return found

    print(f"准备 Whisper 模型：{name} -> {root}")
    from faster_whisper import WhisperModel

    WhisperModel(name, device=asr.get("device", "cpu"),
                 compute_type=asr.get("compute_type", "int8"),
                 cpu_threads=int(asr.get("cpu_threads", 8)),
                 download_root=root)
    print("[OK] Whisper 模型就绪")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查不下载")
    ap.add_argument("--all", action="store_true", help="把所有引擎的模型都准备好")
    args = ap.parse_args()

    cfg = load_config()
    proxy = (cfg.get("llm", {}).get("proxy")
             or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY"))
    backend = (cfg.get("asr", {}).get("backend") or "sensevoice").lower()

    print(f"BASE_DIR = {BASE_DIR}")
    print(f"识别引擎 = {backend}")
    print(f"代理     = {proxy or '（未使用）'}")

    ok = ensure_speakers(cfg, proxy, args.check)
    if backend in ("sensevoice", "sv", "sense_voice") or args.all:
        ok = ensure_sensevoice(cfg, proxy, args.check) and ok
    if backend in ("paraformer", "pf") or args.all:
        ok = ensure_paraformer(cfg, proxy, args.check) and ok
    if backend in ("whisper", "fw", "faster-whisper") or args.all:
        ok = ensure_whisper(cfg, args.check) and ok

    if ok:
        print("\n所需模型全部就绪。")
        return 0
    print("\n有模型缺失，运行 python setup_models.py 下载。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
