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


class SpeechPipelineTest(unittest.TestCase):
    def test_continuous_speech_stays_within_model_limit(self):
        import numpy as np
        from asr_engine import chunk_by_energy
        audio = np.ones(21 * 16000, dtype=np.float32)
        parts = chunk_by_energy(audio)
        self.assertTrue(all(len(piece) <= 8 * 16000 for _, piece in parts))
        self.assertEqual(sum(len(piece) for _, piece in parts), len(audio))

    def test_qwen_without_word_timestamps_respects_speaker_change(self):
        import numpy as np
        from unittest.mock import Mock, patch
        import transcribe
        from common import write_wav_float
        engine = Mock()
        engine.name = "Qwen3-ASR-1.7B"
        engine.transcribe.side_effect = lambda audio: [
            dict(start=0, end=len(audio)/16000, words=[], text="甲发言" if audio[0] > 0 else "乙发言")]
        with tempfile.TemporaryDirectory() as tmp, patch.object(transcribe, "create_engine", return_value=engine), \
                patch.object(transcribe, "diarize", return_value=[(0, 2, 0), (2, 5, 1)]), \
                patch.object(transcribe.voices, "reconcile"):
            path = Path(tmp)/"two.wav"
            write_wav_float(str(path), np.repeat([.2, -.2], [32000, 48000]), 16000)
            rows = transcribe.process_session({"diarization": {}}, str(path), do_correct=False, do_summary=False)["utterances"]
            self.assertEqual([(r["start"], r["text"]) for r in rows], [(0, "甲发言"), (2, "乙发言")])
            self.assertNotEqual(rows[0]["speaker"], rows[1]["speaker"])

    def test_live_models_released_even_on_failure(self):
        from unittest.mock import Mock
        from realtime import RealtimeTranscriber
        for failure in (None, RuntimeError("mock")):
            rt = RealtimeTranscriber({}, "")
            rt._load = Mock(side_effect=failure)
            rt.engine = rt.vad = rt.extractor = Mock()
            rt.q.put(None)
            rt._run()
            self.assertIsNone(rt.engine)
            self.assertIsNone(rt.extractor)
            self.assertIsNone(rt.vad)
            self.assertFalse(rt.ready)
