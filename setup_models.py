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
import shutil
import sys
import tarfile
import tempfile
import urllib.request

from voice_profiles import V2, SILERO
from common import QWEN_LARGE_DIR, QWEN_LARGE_FILES, BASE_DIR, QWEN_ASR_DIR, QWEN_ASR_FILES, load_config, realtime_backend, resolve_path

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
    op = _opener(proxy)
    print(f"  下载 {url}\n    -> {dest}")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(dest)) as tmp_dir:
        tmp = os.path.join(tmp_dir, "download")
        with op.open(url, timeout=180) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total:
                    pct = done * 100 // total
                    print(f"\r    {pct:3d}%  {done / 1e6:7.1f} MB", end="", flush=True)
            if not done or (total and done != total):
                raise OSError("下载不完整，请重试")
        os.replace(tmp, dest)
        print()


def _install_archive(url: str, archive: str, files: dict[str, str], proxy: str | None) -> None:
    """从发布包复制缺失的成员到配置指定的位置。"""
    missing = {dest: name for dest, name in files.items() if not os.path.isfile(dest)}
    if not missing:
        return
    if any(os.path.isdir(dest) for dest in missing):
        raise ValueError("请在配置中指定模型和词表的文件路径")
    package = os.path.basename(url).removesuffix(".tar.bz2")

    def extract():
        with tarfile.open(archive, "r:bz2") as tf:
            for member in tf:
                if not member.isfile() or not member.size:
                    continue
                for dest, name in list(missing.items()):
                    if member.name.removeprefix("./") != f"{package}/{name}":
                        continue
                    parent = os.path.dirname(dest)
                    os.makedirs(parent, exist_ok=True)
                    with tempfile.TemporaryDirectory(dir=parent) as tmp_dir:
                        tmp = os.path.join(tmp_dir, "model")
                        with tf.extractfile(member) as src, open(tmp, "wb") as out:
                            shutil.copyfileobj(src, out, length=1 << 20)
                        os.replace(tmp, dest)
                    del missing[dest]
                if not missing:
                    return
        raise tarfile.ReadError(f"压缩包缺少所需文件：{', '.join(missing.values())}")

    if os.path.isfile(archive):
        try:
            extract()
            return
        except (EOFError, tarfile.TarError):
            print("  本地压缩包不完整，重新下载…")
    _download(url, archive, proxy)
    extract()


def _report(ok: bool, label: str, path: str) -> bool:
    exists = os.path.isfile(path)
    print(f"[{'OK' if exists else '缺失'}] {label}: {path}")
    return ok and exists


def ensure_speakers(cfg: dict, proxy: str | None, check_only: bool) -> bool:
    ok = True
    seg = resolve_path(cfg["diarization"]["segmentation_model"])
    emb = resolve_path(cfg["diarization"]["embedding_model"])

    if not check_only:
        tar_path = os.path.join(os.path.dirname(seg), "seg.tar.bz2")
        _install_archive(SEG_URL, tar_path, {seg: "model.onnx"}, proxy)
    ok = _report(ok, "说话人分割模型", seg)

    if not os.path.isfile(emb) and not check_only:
        url = EMB_URL.rsplit("/", 1)[0] + "/" + os.path.basename(V2) if emb == resolve_path(V2) else EMB_URL
        _download(url, emb, proxy)
    ok = _report(ok, "声纹模型", emb)
    return ok


def ensure_sensevoice(cfg: dict, proxy: str | None, check_only: bool) -> bool:
    asr = cfg["asr"]
    model = resolve_path(asr.get("sensevoice_model", ""))
    tokens = resolve_path(asr.get("sensevoice_tokens", ""))
    files = {model: "model.int8.onnx" if model.endswith(".int8.onnx") else "model.onnx",
             tokens: "tokens.txt"}
    realtime = asr.get("sensevoice_model_realtime")
    if realtime:
        rt = resolve_path(realtime)
        files.setdefault(rt, "model.onnx" if os.path.basename(rt) == "model.onnx" else "model.int8.onnx")
    if not check_only:
        archive = os.path.join(os.path.dirname(model), "sensevoice.tar.bz2")
        # 设备测试使用发布包附带的中文样音；已有模型无需为样音单独下载整包。
        if os.path.isfile(archive) or not all(os.path.isfile(path) for path in files):
            files[os.path.join(os.path.dirname(model), "test_wavs", "zh.wav")] = "test_wavs/zh.wav"
        _install_archive(SENSEVOICE_URL, archive, files, proxy)
    ok = _report(True, "SenseVoice 精修模型", model)
    if realtime and rt != model:
        ok = _report(ok, "SenseVoice 实时模型", rt)
    return _report(ok, "SenseVoice 词表", tokens)


def ensure_paraformer(cfg: dict, proxy: str | None, check_only: bool) -> bool:
    asr = cfg["asr"]
    model = resolve_path(asr.get("paraformer_model", ""))
    tokens = resolve_path(asr.get("paraformer_tokens", ""))
    if not check_only:
        archive = os.path.join(os.path.dirname(model), "paraformer.tar.bz2")
        member = "model.onnx" if os.path.basename(model) == "model.onnx" else "model.int8.onnx"
        _install_archive(PARAFORMER_URL, archive, {model: member, tokens: "tokens.txt"}, proxy)
    return _report(_report(True, "Paraformer 模型", model), "Paraformer 词表", tokens)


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
    ap.add_argument("--large", action="store_true", help="Install Qwen3-ASR-1.7B for offline notes")
    args = ap.parse_args()

    cfg = load_config()
    proxy = (cfg.get("llm", {}).get("proxy")
             or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY"))
    backend = (cfg.get("asr", {}).get("backend") or "sensevoice").lower()

    print(f"BASE_DIR = {BASE_DIR}")
    print(f"会后本地引擎 = {backend}")
    print(f"实时转写引擎 = {realtime_backend(cfg)}")
    print(f"代理     = {'已配置' if proxy else '未配置'}")

    ok = True
    for name, url in [(V2, EMB_URL.rsplit("/", 1)[0] + "/" + os.path.basename(V2)),
                      (SILERO, "https://raw.githubusercontent.com/snakers4/silero-vad/v5.1.2/src/silero_vad/data/silero_vad.onnx")]:
        path = resolve_path(name)
        if not args.check and not os.path.isfile(path):
            _download(url, path, proxy)
        ok = _report(ok, os.path.basename(name), path)
    ok = ensure_speakers(cfg, proxy, args.check) and ok
    engines = {backend}
    if cfg.get("realtime", {}).get("enabled", True):
        engines.add(realtime_backend(cfg))
    if args.large or args.all or "qwen3-asr-1.7b" in engines:
        revision = "7278e1e70fe206f11671096ffdd38061171dd6e5"
        for name in QWEN_LARGE_FILES:
            path = os.path.join(resolve_path(QWEN_LARGE_DIR), name)
            if not args.check and not os.path.isfile(path):
                _download(f"https://huggingface.co/Qwen/Qwen3-ASR-1.7B/resolve/{revision}/{name}", path, proxy)
            ok = _report(ok, name, path)
    if "qwen3-asr-0.6b" in engines or args.all:
        revision = "5eb144179a02acc5e5ba31e748d22b0cf3e303b0"
        for name in QWEN_ASR_FILES:
            path = os.path.join(resolve_path(QWEN_ASR_DIR), name)
            if not args.check and not os.path.isfile(path):
                _download(f"https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/{revision}/{name}", path, proxy)
            ok = _report(ok, "千问 " + name, path)
    if engines.intersection(("sensevoice", "sv", "sense_voice")) or args.all:
        ok = ensure_sensevoice(cfg, proxy, args.check) and ok
    if engines.intersection(("paraformer", "pf")) or args.all:
        ok = ensure_paraformer(cfg, proxy, args.check) and ok
    if engines.intersection(("whisper", "fw", "faster-whisper")) or args.all:
        ok = ensure_whisper(cfg, args.check) and ok

    if ok:
        print("\n所需模型全部就绪。")
        if args.large and backend != "qwen3-asr-1.7b":
            print("启用 1.7B 精修：Settings → Speech & transcription → Post-meeting engine → Qwen3-ASR 1.7B")
        return 0
    flag = " --all" if args.all else " --large" if args.large else ""
    print(f"\n有模型缺失，运行 python setup_models.py{flag} 下载。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
