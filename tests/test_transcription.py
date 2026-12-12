import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"


class OfflineTranscriptionTest(unittest.TestCase):
    @unittest.skipUnless((MODEL / "model.onnx").is_file(), "请先运行 setup_models.py 安装默认模型")
    def test_transcribe_bundled_chinese_sample(self):
        with tempfile.TemporaryDirectory(prefix="meeting test ") as tmp:
            audio = Path(tmp) / "测试 录音.wav"
            shutil.copyfile(MODEL / "test_wavs/zh.wav", audio)
            command = (["cmd.exe", "/d", "/c", "run_transcribe.bat"] if os.name == "nt"
                       else [sys.executable, "transcribe.py"])
            env = dict(os.environ, VOICE_RECORD_CONFIG=str(ROOT / "config.example.json"))
            subprocess.run([*command, str(audio), "--no-correct", "--no-summary", "--quiet"],
                           cwd=ROOT, env=env, stdin=subprocess.DEVNULL, check=True, timeout=120)
            rows = json.loads((audio.parent / "transcript.json").read_text(encoding="utf-8"))["utterances"]
            text = "".join(row["text"] for row in rows)
            self.assertIn("早上", text)
            self.assertIn("下午", text)
            self.assertIn("下午", (audio.parent / "transcript.md").read_text(encoding="utf-8"))
