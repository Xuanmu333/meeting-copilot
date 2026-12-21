import io
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import asr_engine
import setup_models
from common import check_models_status


class SenseVoiceSetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.model = self.root / "refined" / "asr.onnx"
        self.tokens = self.root / "labels" / "vocab.txt"
        self.live = self.root / "live" / "asr.onnx"
        self.cfg = {
            "asr": {"sensevoice_model": str(self.model), "sensevoice_tokens": str(self.tokens),
                    "sensevoice_model_realtime": str(self.live)},
            "diarization": {},
        }
        for key in ("embedding_model", "segmentation_model"):
            p = self.root / key
            p.write_bytes(b"fixture")
            self.cfg["diarization"][key] = str(p)
        self.stdout = io.StringIO()
        ctx = redirect_stdout(self.stdout)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def write_archive(self, url, dest, _proxy):
        package = Path(url).name.removesuffix(".tar.bz2")
        Path(dest).parent.mkdir(exist_ok=True, parents=True)
        with tarfile.open(dest, "w:bz2") as tf:
            for name in ("model.onnx", "model.int8.onnx", "tokens.txt", "test_wavs/zh.wav"):
                data = name.encode()
                member = tarfile.TarInfo(f"./{package}/{name}")
                member.size = len(data)
                tf.addfile(member, io.BytesIO(data))

    def test_install_custom_paths_and_repair_each_missing_file_from_cache(self):
        with patch.object(setup_models, "_download", side_effect=self.write_archive) as download:
            self.assertFalse(setup_models.ensure_sensevoice(self.cfg, None, True))
            download.assert_not_called()
            self.assertTrue(setup_models.ensure_sensevoice(self.cfg, None, False))
            self.assertEqual(self.model.read_bytes(), b"model.onnx")
            self.assertEqual((self.model.parent / "test_wavs" / "zh.wav").read_bytes(), b"test_wavs/zh.wav")
            self.model.write_bytes(b"existing")
            for target, expected in ((self.live, b"model.int8.onnx"), (self.tokens, b"tokens.txt")):
                with self.subTest(target=target):
                    target.unlink()
                    self.assertFalse(setup_models.ensure_sensevoice(self.cfg, None, True))
                    self.assertFalse(check_models_status(self.cfg)["ready"])
                    with patch.dict(sys.modules, {"sherpa_onnx": Mock()}):
                        with self.assertRaises(FileNotFoundError) as error:
                            asr_engine.SenseVoiceEngine(self.cfg, realtime=True)
                        self.assertIn(str(target), str(error.exception))
                    self.assertTrue(setup_models.ensure_sensevoice(self.cfg, None, False))
                    self.assertEqual(target.read_bytes(), expected)
                    self.assertEqual(self.model.read_bytes(), b"existing")
                    self.assertTrue(check_models_status(self.cfg)["ready"])
            download.assert_called_once()

    def test_unconfigured_realtime_uses_refinement_model(self):
        del self.cfg["asr"]["sensevoice_model_realtime"]
        with patch.object(setup_models, "_download", side_effect=self.write_archive):
            self.assertTrue(setup_models.ensure_sensevoice(self.cfg, None, False))
        self.assertTrue(check_models_status(self.cfg)["ready"])
        with patch.dict(sys.modules, {"sherpa_onnx": Mock()}) as mods:
            asr_engine.SenseVoiceEngine(self.cfg, realtime=True)
            args = mods["sherpa_onnx"].OfflineRecognizer.from_sense_voice.call_args.kwargs
            self.assertEqual((args["model"], args["tokens"]), (str(self.model), str(self.tokens)))

    def test_model_check_hides_proxy_address(self):
        self.cfg["llm"] = {"proxy": "http://proxy.example.invalid:1234"}
        with patch.object(setup_models, "load_config", return_value=self.cfg), \
             patch.object(sys, "argv", ["setup_models.py", "--check"]):
            self.assertEqual(setup_models.main(), 1)
        self.assertNotIn("proxy.example.invalid", self.stdout.getvalue())
        self.assertIn("已配置", self.stdout.getvalue())

    def test_check_large_verifies_live_refinement_and_speaker_models_without_download(self):
        self.cfg["asr"]["backend"] = "qwen3-asr-0.6b"
        paths = [self.root / name for name in (setup_models.V2, setup_models.SILERO)]
        for folder, names in ((setup_models.QWEN_ASR_DIR, setup_models.QWEN_ASR_FILES),
                              (setup_models.QWEN_LARGE_DIR, setup_models.QWEN_LARGE_FILES)):
            paths.extend(self.root / folder / name for name in names)
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        with patch.object(setup_models, "load_config", return_value=self.cfg), \
             patch.object(setup_models, "resolve_path", side_effect=lambda p: str(self.root / p)), \
             patch.object(setup_models, "_download") as download, \
             patch.object(sys, "argv", ["setup_models.py", "--large", "--check"]):
            self.assertEqual(setup_models.main(), 0)
            for path in paths:
                with self.subTest(path=path.name):
                    path.unlink()
                    self.assertEqual(setup_models.main(), 1)
                    path.write_bytes(b"fixture")
            download.assert_not_called()
            self.assertEqual(self.cfg["asr"]["backend"], "qwen3-asr-0.6b")
