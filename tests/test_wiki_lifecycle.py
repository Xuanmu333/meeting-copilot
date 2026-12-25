"""Local tests for transcript handoff and application shutdown, without audio devices."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import app
import common

with patch.dict(os.environ, VOICE_RECORD_CONFIG=str(Path(common.BASE_DIR) / "config.example.json")):
    import server


class WikiLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = {"audio": {"output_dir": str(self.root)}, "ui": {"auto_summary": False}}
        for p in (patch.object(server.APP, "cfg", self.cfg), patch.object(server.APP, "jobs", {}),
                  patch.object(server.APP, "session", None)):
            p.start()
            self.addCleanup(p.stop)
        self.wiki = Mock(root=self.root)
        self.wiki.activity.return_value = {"mode": "learn", "state": "idle"}
        self.httpd = server.MeetingServer.__new__(server.MeetingServer)
        self.httpd.wiki = Mock(return_value=self.wiki)
        self.httpd.wiki_wakeup = threading.Event()
        self.httpd.quit_requested = threading.Event()
        self.handler = Mock(server=self.httpd)
        self.handler._json.side_effect = lambda data: data

    def test_startup_and_completion_while_indexing_wake_local_wiki(self):
        wiki = server.MeetingWiki(self.root)
        wiki.brain.exe = None
        wiki.set_mode("local")
        folder = self.root / "A"
        folder.mkdir()
        (folder / "session.json").write_text('{"title":"Review"}')
        (folder / "transcript.json").write_text('{"utterances":[{"text":"first"}]}')
        with patch.object(server.ThreadingHTTPServer, "__init__", return_value=None), \
                patch("server.threading.Thread"):
            httpd = server.MeetingServer()
        httpd._wiki = wiki
        done = threading.Event()
        snapshots = []
        update = wiki.update

        def process(cfg, **kwargs):
            update(cfg, **kwargs)
            snapshots.append([r["text"] for r in wiki.entries])
            if len(snapshots) == 1:
                (folder / "transcript.json").write_text('{"utterances":[{"text":"second"}]}')
                httpd.transcript_ready(folder, "Review")
                snapshots.append(httpd.wiki_activity()["state"])
            else:
                done.set()

        with patch.object(wiki, "update", process), patch("meeting_wiki.LLMClient.chat") as chat:
            thread = threading.Thread(target=httpd._maintain_wiki, daemon=True)
            thread.start()
            try:
                self.assertTrue(done.wait(3))
            finally:
                httpd.wiki_stopped.set()
                httpd.wiki_wakeup.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(snapshots, [["first"], "queued", ["second"]])
            chat.assert_not_called()
        for mode, excluded in (("off", []), ("learn", ["A"])):
            wiki.set_mode(mode, excluded)
            httpd.wiki_wakeup.clear()
            httpd.transcript_ready(folder, "Review")
            self.assertFalse(httpd.wiki_wakeup.is_set())

    def test_live_fallback_wakes_wiki_with_final_text_before_notes(self):
        session = server.LiveSession(self.cfg, title="评审", sys_id=None, mic_id=None, out_root=str(self.root))
        Path(session.session_dir).mkdir()
        session.transcript_ready = self.httpd.transcript_ready
        session.utterances = [{"t": 0, "end": 1, "speaker": "A", "text": "测试"}]
        session.name_map["A"] = "张工"
        self.cfg["ui"]["auto_summary"] = True
        with patch("transcribe.process_session", side_effect=RuntimeError("offline")), \
                patch("common.LLMClient", return_value=Mock(enabled=True)), \
                patch("insights.structured_summary", side_effect=RuntimeError("no notes")) as notes:
            session._post_process()
        notes.assert_called_once()
        self.assertTrue(self.httpd.wiki_wakeup.is_set())
        self.wiki.queue.assert_called_once_with(session.session_id, session.title)
        doc = json.loads((Path(session.session_dir) / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["utterances"][0]["speaker"], "张工")

    def test_reprocess_queues_and_keeps_results_if_wiki_unavailable(self):
        folder = self.root / "A"
        folder.mkdir()
        (folder / "session.json").write_text('{"title":"A review"}')
        row = dict(speaker="A", text="Done", start=0, end=1)
        server.APP.jobs["A"] = {}

        def run(sid, work):
            work(Mock())

        with patch("server.start_job", run), \
                patch("transcribe.process_session", return_value={"utterances": [row], "meta": {}}):
            server.Handler._api_post(self.handler, "/api/sessions/A/process", {"summary": False})
            self.wiki.queue.assert_called_once_with("A", "A review")
            self.assertTrue(self.httpd.wiki_wakeup.is_set())
            self.wiki.queue.side_effect = OSError("unavailable")
            server.Handler._api_post(self.handler, "/api/sessions/A/process", {"summary": False})
            self.assertTrue((folder / "transcript.md").is_file())

    def test_polling_state_does_not_reindex_or_load_full_status(self):
        self.wiki.activity.return_value = {"mode": "learn", "state": "learning", "session_id": "A"}
        data = server.Handler._api_get(self.handler, "/api/state", {})
        self.assertEqual(data["wiki_activity"], self.wiki.activity.return_value)
        self.wiki.activity.side_effect = KeyError("mode")
        data = server.Handler._api_get(self.handler, "/api/state", {})
        self.assertEqual(data["wiki_activity"]["state"], "retry")
        self.wiki.update.assert_not_called()
        self.wiki.status.assert_not_called()

    def test_quit_requires_explicit_confirmation_and_never_discards_recording(self):
        def quit(confirm=False):
            return server.Handler._api_post(self.handler, "/api/quit", {"confirm": confirm})

        for state in ("queued", "indexing", "learning", "writing", "retry"):
            self.wiki.activity.return_value = {"mode": "learn", "state": state}
            self.assertTrue(quit("true")["confirmation_required"])
            self.assertFalse(self.httpd.quit_requested.is_set())
        self.wiki.activity.return_value = {"mode": "off", "state": "off"}
        server.APP.jobs["A"] = {"running": True}
        self.assertEqual(quit()["processing"], ["A"])
        server.APP.session = Mock(ended_at=None)
        quit(True)
        self.assertEqual(self.handler._err.call_args.args[1], 409)
        self.assertFalse(self.httpd.quit_requested.is_set())
        server.APP.session = None
        self.assertFalse(quit(True)["confirmation_required"])
        self.assertTrue(self.httpd.quit_requested.is_set())

    def test_console_quit_confirms_before_saving_recording(self):
        session = server.APP.session = Mock(ended_at=None)
        with patch.object(self.httpd.quit_requested, "wait", side_effect=[KeyboardInterrupt, KeyboardInterrupt, True]):
            app.wait_for_quit(self.httpd)
        session.stop.assert_called_once()
        self.assertTrue(self.httpd.quit_requested.is_set())
