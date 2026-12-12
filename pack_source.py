# -*- coding: utf-8 -*-
"""把源码打成 zip（排除模型、录音、日志、窗口 profile 和真实 config.json）。"""
import os
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE, "dist")
OUT = os.path.join(OUT_DIR, "carbon-to-silicon-src.zip")

EXCLUDE_DIRS = {".git", "models", "recordings", "logs", ".window-profile",
                "__pycache__", "dist", ".meeting-wiki", ".trash", ".venv", "venv", ".pytest_cache"}
EXCLUDE_FILES = {"config.json", ".DS_Store", "Thumbs.db", "desktop.ini"}

os.makedirs(OUT_DIR, exist_ok=True)
if os.path.exists(OUT):
    os.remove(OUT)

count = 0
with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk(BASE):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for f in files:
            if f in EXCLUDE_FILES or f.endswith((".pyc", ".wav", ".onnx")):
                continue
            full = os.path.join(root, f)
            rel = os.path.relpath(full, BASE).replace("\\", "/")
            z.write(full, "carbon-to-silicon/" + rel)
            count += 1

print("files:", count)
print("size KB:", round(os.path.getsize(OUT) / 1024, 1))
print("out:", OUT)
with zipfile.ZipFile(OUT) as z:
    names = z.namelist()
print("has config.json:", any(n.endswith("/config.json") for n in names))
print("has models/:", any("/models/" in n for n in names))
print("sample:", names[:5])
