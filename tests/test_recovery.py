import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

import insights
from meeting_notes import generate, save_notes
import transcribe
import voice_profiles as voices


class RecoveryTests(unittest.TestCase):
    def test_resume_after_timeout_and_preserve_existing_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_notes(root, {"overview": "old"}, {})
            client = Mock(enabled=True, max_input_chars=512, note_chars=512, model="test", base_url="local")
            client.chat.side_effect = ['{"overview":"first"}', RuntimeError("timeout")]
            rows = [dict(text="a"*480), dict(text="b"*480)]
            with self.assertRaises(RuntimeError):
                insights.structured_summary(client, rows, directory=root)
            self.assertEqual(json.loads((root / "summary.json").read_text())["overview"], "old")
            self.assertEqual(json.loads((root / "notes-pending.json").read_text())["completed"], 1)
            client.chat.reset_mock()
            client.chat.side_effect = ['{"overview":"second"}', RuntimeError("timeout")]
            notes = insights.structured_summary(client, rows, directory=root)
            self.assertIn("bbb", client.chat.call_args_list[0].args[0][1]["content"])
            self.assertEqual(notes["overview"], "first\nsecond")
            save_notes(root, notes, {})
            self.assertTrue((root / "summary.previous.md").exists())
            self.assertFalse((root / "notes-pending.json").exists())

    def test_five_hour_transcript_and_oversize_turn(self):
        client = Mock(enabled=True, max_input_chars=24000, note_chars=3200, model="test", base_url="local")
        def reply(messages, **kwargs):
            text = messages[1]["content"]
            if len(text) > 1100:
                raise RuntimeError("context length exceeded")
            return json.dumps({"overview": "summary", "decisions": [text]})
        client.chat.side_effect = reply
        rows = [dict(start=i*10, text=str(i)+"中文发言"*16) for i in range(1800)]
        rows.append(dict(start=18000, text="超长发言"*2000))
        notes = insights.structured_summary(client, rows)
        self.assertIn("1799中文", "".join(notes["decisions"]))
        self.assertIn("超长发言", "".join(notes["decisions"]))

    def test_invalid_replies_never_become_success(self):
        client = Mock(max_input_chars=512, note_chars=512, model="test", base_url="local")
        for reply in ("", "{}", '{"overview":"  "}', '{"overview":"truncated'):
            client.chat.return_value = reply
            with self.assertRaises(RuntimeError):
                generate(client, "test", "hello", None, print)

    def test_transcription_retry_uses_completed_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            batch = np.zeros(300*16000+1, dtype=np.float32)
            engine = Mock()
            engine.transcribe.side_effect = [[dict(start=0,end=1)], RuntimeError("offline"), [dict(start=0,end=1)]]
            with self.assertRaises(RuntimeError):
                transcribe.transcribe_windows(engine, batch, Path(tmp), print)
            result = transcribe.transcribe_windows(engine, batch, Path(tmp), print)
            self.assertEqual([s["start"] for s in result], [0, 300])
            self.assertEqual(engine.transcribe.call_count, 3)

    def test_new_speaker_requires_evidence(self):
        pool = voices.SpeakerPool()
        a, b = np.eye(2, dtype=np.float32)
        self.assertEqual(pool.assign(a, 3, .55), 0)
        self.assertIsNone(pool.assign(b, .7, .55))
        self.assertIsNone(pool.assign(b, 3, .55))
        self.assertEqual(pool.assign(b, 3, .55), 1)
        self.assertEqual(pool.assign(a, 3, .55), 0)
        self.assertNotEqual(voices.label("Speaker ", 26), voices.label("Speaker ", 0))

    def test_reconcile_respects_overlap(self):
        vec = np.array([1, 0], np.float32)
        labels = {0: "A", 1: "B", 2: "C"}
        turns = [(0, 4, 0), (5, 9, 1), (6, 10, 2)]
        with patch.object(voices, "extractor"), patch.object(voices, "embedding", return_value=vec):
            voices.reconcile({}, np.zeros(160000), turns, labels, True)
        self.assertEqual(labels, {0: "A", 1: "A", 2: "C"})

    def test_profile_lifecycle(self):
        from common import resolve_path, read_wav_float, write_wav_float
        samples = list(Path(resolve_path("models")).glob("*/test_wavs/zh.wav"))
        if not samples or not Path(resolve_path(voices.V2)).exists():
            self.skipTest("Requires local example and V2")
        cfg = {"diarization":{"embedding_model": voices.V2, "recognize_profiles": True}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(voices, "STORE", Path(tmp)/"test.db"):
            audio, rate = read_wav_float(str(samples[0]))
            wav = Path(tmp)/"double.wav"
            write_wav_float(str(wav), np.tile(audio, 2), rate)
            voices.enroll(cfg, "test", wav.read_bytes())
            vector = voices.embedding(voices.extractor(cfg), audio)
            self.assertEqual(voices.identify(cfg, vector), "test")
            self.assertIsNone(voices.identify({}, vector))
            voices.remove(voices.profiles()[0]["id"])
            self.assertIsNone(voices.identify(cfg, vector))

    def test_live_sample_merge_and_later_speech(self):
        from session_manager import LiveSession
        with tempfile.TemporaryDirectory() as tmp:
            session = LiveSession({}, title="test", mic_id=None, sys_id=None, out_root=tmp)
            Path(session.session_dir).mkdir()
            item = dict(track="sys", t=0, end=2, clip=np.full(32000, .1, np.float32))
            for label in ["A", "B"]:
                session._add_utterance(dict(item, speaker=label))
            session.merge_speakers("B", "A")
            session.rename_speaker("A", "Test")
            session._add_utterance(dict(item, speaker="B"))
            session._add_utterance(dict(item, speaker="Test"))
            self.assertEqual(list(session.speakers), ["A"])
            self.assertEqual(session.name_map["B"], "Test")
            self.assertNotIn("clip", session.utterances[0])
            wav, enabled, name = voices.preview({"diarization": {}}, session.clips["A"])
            self.assertEqual(len(wav), 8*32000+44)
            self.assertFalse(enabled)
            self.assertIsNone(name)

    def test_preview_avoids_overlapping_turns(self):
        from common import write_wav_float
        with tempfile.TemporaryDirectory() as tmp, patch.object(voices, "detector", return_value=None):
            write_wav_float(str(Path(tmp)/"sys.wav"), np.full(160000, .2), 16000)
            turns = [dict(track="sys", speaker=s, start=a, end=b)
                     for s,a,b in [("A",0,6),("B",2,4),("A",7,10)]]
            clips = voices.recorded_clips(tmp, turns, "A")
            self.assertEqual([len(x) for _,x in clips], [48000])
            with self.assertRaises(ValueError):
                voices.preview({}, voices.recorded_clips(tmp, turns, "B"))

    def test_uncertain_match_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(voices, "STORE", Path(tmp)/"test.db"):
            cfg = {"diarization":{"embedding_model":"test","recognize_profiles":True}}
            with voices.closing(voices.database()) as db, db:
                db.execute("INSERT INTO profiles VALUES ('id','Test','test',?,1,'now')",
                           (np.array([1,0], np.float32).tobytes(),))
            vector = np.array([.6,.8],np.float32)
            self.assertIsNone(voices.identify(cfg, vector))
            self.assertEqual(voices.identify(cfg, vector, suggest=True), "Test")
            borderline = np.array([.75, np.sqrt(1-.75**2)], np.float32)
            self.assertEqual(voices.identify(cfg, borderline), "Test")
            self.assertIsNone(voices.identify(cfg, borderline, short=True))
            labels = {0: "A", 1: "B"}
            with patch.object(voices, "extractor"), patch.object(voices, "embedding") as encode:
                voices.reconcile(cfg, np.zeros(160000), [(0, 4, 0), (3, 6, 1)], labels, False)
            encode.assert_not_called()
            self.assertEqual(labels, {0: "A", 1: "B"})
