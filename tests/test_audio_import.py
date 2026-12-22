"""Exercise raw audio upload with synthetic audio and isolated local data."""
import base64
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import common
import transcribe
import voice_profiles as voices
from meeting_wiki import MeetingWiki

with patch.dict(os.environ, VOICE_RECORD_CONFIG=str(Path(common.BASE_DIR) / "config.example.json")):
    import server


def sample(seconds=6, width=2):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, width, 16000, 0, "NONE", ""))
        f.writeframes(b"\x10" * (seconds * width * 16000))
    return buf.getvalue()


class AudioImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="中文 测试 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "会议记录"
        cfg = {"audio": {"output_dir": str(self.root)}, "ui": {"auto_summary": False},
               "diarization": {"recognize_profiles": True, "embedding_model": "test.onnx"}}
        with patch.object(server, "load_config", return_value=cfg):
            app = server.App()
        for p in (patch.object(server, "APP", app), patch.object(server.Handler, "_trace"),
                  patch.object(voices, "STORE", Path(tmp.name) / "voices.sqlite3")):
            p.start()
            self.addCleanup(p.stop)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.base = f"http://127.0.0.1:{httpd.server_port}"

    def upload(self, audio, process=False, filename="低温 + 验证.WAV"):
        query = urllib.parse.urlencode(dict(filename=filename, title="研发 & 供应链", process=int(process)))
        req = urllib.request.Request(self.base + "/api/sessions/import?" + query, data=audio,
                                     headers={"Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=5) as res:
            return json.load(res)["session"]

    def test_consent_from_meeting_a_enables_recognition_in_meeting_b(self):
        from realtime import RealtimeTranscriber

        def voice(action, **body):
            request = urllib.request.Request(self.base + "/api/voices/" + action, data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json", "Origin": self.base})
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.load(response)

        cfg = server.APP.cfg
        cfg["diarization"]["recognize_profiles"] = False
        config = self.root.parent / "config.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        a = self.root / self.upload(sample())["id"]
        turn = dict(speaker="Speaker A", track="sys", start=0, end=6, text="测试")
        (a / "transcript.json").write_text(json.dumps({"utterances": [turn]}), encoding="utf-8")
        with patch.dict(os.environ, VOICE_RECORD_CONFIG=str(config)), \
                patch.object(voices, "detector", return_value=None), patch.object(voices, "extractor"), \
                patch.object(voices, "embedding", return_value=np.array([1, 0], np.float32)):
            clip = voice("preview", id=a.name, label=turn["speaker"])
            self.assertFalse(clip["enabled"])
            self.assertTrue(clip["enough"])
            for options in ({"consent": True}, {"enable_identification": True}):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    voice("enroll", audio=clip["audio"], name="张工", **options)
                self.assertEqual(error.exception.code, 403)
            with self.assertRaises(urllib.error.HTTPError) as error:
                voice("enroll", audio=base64.b64encode(sample(2)).decode(), name="张工",
                      consent=True, enable_identification=True)
            self.assertEqual(error.exception.code, 400)
            self.assertFalse(server.APP.cfg["diarization"]["recognize_profiles"])
            self.assertFalse(voices.STORE.exists())
            voice("enroll", audio=clip["audio"], name="张工", consent=True, enable_identification=True)

            cfg = common.load_config(str(config))
            self.assertTrue(cfg["diarization"]["recognize_profiles"])
            speaker = RealtimeTranscriber(cfg, "")
            for track in ("sys", "mic"):
                self.assertEqual(speaker._speaker_for(track, np.ones(24000, np.float32)), "张工")
            b = self.root / "B"
            b.mkdir()
            (b / "mic.wav").write_bytes(sample())
            (b / "session.json").write_text(json.dumps({"tracks": {"mic": {"file": "mic.wav"}}}))
            engine = Mock()
            engine.name = "test"
            engine.transcribe.return_value = [dict(start=0, end=6, text="测试", words=[])]
            with patch.object(transcribe, "create_engine", return_value=engine):
                for shared in (True, False):
                    cfg["diarization"]["diarize_mic"] = shared
                    with patch.object(transcribe, "diarize", return_value=[(0, 6, 0)]):
                        data = transcribe.process_session(cfg, str(b), do_summary=False, do_correct=False)
                    self.assertEqual(data["utterances"][0]["speaker"], "张工")

    def test_upload_transcribe_recognize_and_index(self):
        wav = sample()
        engine = Mock()
        engine.name = "test"
        engine.transcribe.return_value = [dict(start=0, end=6, text="低温复测通过", words=[])]
        with patch.object(transcribe, "create_engine", return_value=engine), \
                patch.object(transcribe, "diarize", return_value=[(0, 6, 0)]), \
                patch.object(voices, "detector", return_value=None), patch.object(voices, "extractor"), \
                patch.object(voices, "embedding", return_value=np.array([1, 0], np.float32)):
            voices.enroll(server.APP.cfg, "测试工程师", wav)
            sid = self.upload(wav, process=True)["id"]
            deadline = time.monotonic() + 5
            job = server.APP.jobs[sid]
            while job["running"] and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(job["done"])
            self.assertIsNone(job["error"])
        self.assertEqual((self.root / sid / "sys.wav").read_bytes(), wav)
        detail = server.session_detail(sid)
        self.assertEqual(detail["title"], "研发 & 供应链")
        self.assertEqual(detail["devices"], ["低温 + 验证.WAV"])
        self.assertEqual(detail["utterances"][0]["speaker"], "测试工程师")
        wiki = MeetingWiki(self.root)
        wiki.brain.exe = None
        wiki.set_mode("local")
        wiki.update({})
        self.assertEqual(wiki.search("低温复测")[0]["session_id"], sid)

    def test_invalid_audio_leaves_no_partial_session(self):
        for data in (b"", sample(0), sample()[:-1], sample(width=3), b"invalid wav"):
            with self.subTest(size=len(data)), self.assertRaises(urllib.error.HTTPError) as err:
                self.upload(data)
            self.assertEqual(err.exception.code, 400)
            self.assertFalse(list(self.root.glob("*")))

    def test_stream_limits_and_interrupted_upload(self):
        req = urllib.request.Request(self.base + "/api/sessions/import?filename=test.wav", data=b"",
                                     headers={"Content-Type": "application/octet-stream",
                                              "Content-Length": str(4 * 1024**3 + 1)})
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(err.exception.code, 413)
        # Simulate a disconnect during a large upload without allocating a large buffer.
        stream = Mock(wraps=io.BytesIO(sample()))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            server.import_audio_session("", "测试.wav", stream, size=4 * 1024**3)
        self.assertEqual(stream.read.call_args.args[0], 1024**2)
        self.assertFalse(list(self.root.glob("*")))

    def test_multiple_blocks_and_legacy_upload_do_not_overwrite(self):
        wav = sample(35)
        with patch.object(server.time, "strftime", return_value="20261217-130000"):
            first = self.upload(wav)
            body = dict(filename="测试.wav", title=first["title"], process=False,
                        content_base64=base64.b64encode(sample()).decode())
            req = urllib.request.Request(self.base + "/api/sessions/import", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as res:
                second = json.load(res)["session"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual((self.root / first["id"] / "sys.wav").read_bytes(), wav)
        self.assertEqual((self.root / second["id"] / "sys.wav").read_bytes(), sample())
        self.assertFalse(server.APP.jobs)
