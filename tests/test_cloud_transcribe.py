import io
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

import cloud_transcribe
import common
import server
import transcribe


class CloudRefineTests(unittest.TestCase):
    def test_session_key_is_never_saved_or_returned(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "VOICE_RECORD_CONFIG": str(Path(tmp) / "config.json"), "OPENAI_API_KEY": ""
        }):
            app = server.App()
            with self.assertRaisesRegex(ValueError, "API key"):
                app.save_cfg({"asr": {"cloud_refine": True}})
            placeholder = "YOUR_TEST_KEY_HERE"
            app.save_cfg({"asr": {"cloud_refine": True, "session_key": placeholder}})
            app.save_cfg({"asr": {"language": "zh"}})
            self.assertEqual(cloud_transcribe.api_key(app.cfg), placeholder)
            self.assertNotIn(placeholder, Path(os.environ["VOICE_RECORD_CONFIG"]).read_text())
            with patch.object(server, "APP", app):
                settings = server.Handler._settings_payload(None)
            self.assertTrue(settings["asr"]["has_transcription_key"])
            self.assertNotIn(placeholder, json.dumps(settings))
            self.assertTrue(server.App().cfg["asr"]["cloud_refine"])
            self.assertFalse(cloud_transcribe.api_key(server.App().cfg))

    def test_request_uses_transcription_endpoint_and_pcm_wav(self):
        with patch("cloud_transcribe.http.client.HTTPSConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"text":"transcribed"}'
            self.assertEqual(cloud_transcribe.transcribe_clip(np.zeros(16000), "YOUR_TEST_KEY_HERE"), "transcribed")
            connect.assert_called_once_with("api.openai.com", timeout=90)
            method, endpoint, body, headers = connection.request.call_args.args
            self.assertEqual((method, endpoint), ("POST", "/v1/audio/transcriptions"))
            self.assertIn(b"gpt-transcribe", body)
            self.assertIn("multipart/form-data", headers["Content-Type"])
            with wave.open(io.BytesIO(body[body.index(b"RIFF"):])) as wav:
                self.assertEqual((wav.getframerate(), wav.getnframes()), (16000, 16000))
            response.status = 401
            with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
                cloud_transcribe.transcribe_clip(np.zeros(10), "YOUR_TEST_KEY_HERE")

    def test_processing_keeps_local_default_and_recovers_from_partial_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "mic.wav"
            common.write_wav_float(str(audio), np.zeros(64000), 16000)
            segs = [{"start": t, "end": t + 1, "text": "原文", "words": []} for t in (0, 3)]
            cfg = {"asr": {}, "_transcription_session_key": "YOUR_TEST_KEY_HERE"}
            def process():
                return transcribe.process_session(cfg, str(audio), do_summary=False, do_correct=False)
            with patch.object(transcribe, "create_engine"), patch.object(transcribe, "run_asr", return_value=segs), \
                 patch.object(transcribe, "diarize", return_value=[]), patch.object(cloud_transcribe, "transcribe_clip") as request:
                local = process()["utterances"]
                request.assert_not_called()
                cfg["asr"]["cloud_refine"] = True
                request.side_effect = ["临时结果", RuntimeError("HTTP 429")]
                result = process()
                self.assertEqual(local, result["utterances"])
                self.assertIn("429", result["refine_warning"])
                request.side_effect = ["第一段", "第二段"]
                result = process()
                rows = json.loads((audio.parent / "transcript.json").read_text(encoding="utf-8"))["utterances"]
                self.assertEqual([u["text"] for u in rows], ["第一段", "第二段"])
                self.assertEqual([u["start"] for u in rows], [0, 3])
                self.assertFalse(result["refine_warning"])
                cfg["replacements"] = {"第一段": "更正", "原文": "离线更正"}
                request.side_effect = ["第一段", "第二段"]
                self.assertEqual(process()["utterances"][0]["text"], "更正")
                cfg["asr"]["cloud_refine"] = False
                self.assertEqual(process()["utterances"][0]["text"], "离线更正")
