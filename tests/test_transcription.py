import json
import multiprocessing
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"


def _speaker_probe(path, settings, speakers, out):
    from unittest.mock import patch
    import transcribe

    def identify(samples, config, count, report):
        report(1, 2)
        report(2, 2)
        return os.getpid(), len(samples), config, count

    with patch.object(transcribe, "_identify_speakers", identify):
        transcribe._diarize_worker(path, settings, speakers, out)


class OfflineTranscriptionTest(unittest.TestCase):
    def test_separate_speaker_process_reports_progress_and_only_receives_speaker_settings(self):
        import numpy as np
        from common import write_wav_float
        from unittest.mock import patch
        import transcribe
        updates = []
        cfg = {"diarization": {"threshold": 0.5}, "llm": {"unused": True}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(transcribe, "_diarize_worker", _speaker_probe):
            path = str(Path(tmp) / "会议 A.wav")
            write_wav_float(path, np.zeros(48000), 48000)
            pid, samples, settings, speakers = transcribe.diarize(path, cfg, -1, updates.append)
        self.assertNotEqual(pid, os.getpid())
        self.assertEqual((samples, settings, speakers), (16000, cfg["diarization"], -1))
        self.assertEqual(updates, [(1, 2), (2, 2)])
        self.assertNotIn(pid, [p.pid for p in multiprocessing.active_children()])

    def test_unreadable_track_reports_worker_failure(self):
        import transcribe
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "Speaker identification failed"):
                transcribe.diarize(str(Path(tmp) / "missing.wav"), {}, -1)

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
    def test_live_and_offline_qwen_loads_do_not_overlap(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        from asr_engine import create_engine

        loading, release, live_started, live_loading = (threading.Event() for _ in range(4))

        def load(cfg, large):
            if large:
                loading.set()
                release.wait(5)
            else:
                live_loading.set()
            return large

        def live():
            live_started.set()
            return create_engine({"realtime": {"backend": "qwen3-asr-0.6b"}}, realtime=True)

        with patch("asr_engine.QwenRealtimeEngine", load), ThreadPoolExecutor(2) as pool:
            offline = pool.submit(create_engine, {}, "qwen3-asr-1.7b")
            self.assertTrue(loading.wait(2))
            try:
                realtime = pool.submit(live)
                self.assertTrue(live_started.wait(2))
                self.assertFalse(live_loading.wait(.15))
            finally:
                release.set()
            self.assertTrue(offline.result(timeout=2))
            self.assertFalse(realtime.result(timeout=2))
            self.assertTrue(live_loading.is_set())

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
