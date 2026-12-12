import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import followups
from meeting_wiki import MeetingWiki


class TrackingAndMaterialsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_unresolved_item_survives_regeneration_and_requires_explicit_conclusion(self):
        meeting = self.root / "meeting-1"
        meeting.mkdir()
        (self.root / "meeting-2").mkdir()
        rows = [{"text": "温度和固件版本还没有对齐。", "start": 24}]
        summary = {"followups": followups.extract([
            {"title": "批次差异是否来自供应商", "quote": "温度和固件版本还没有对齐"},
            {"title": "其他", "quote": "这句话不存在"}], rows)}
        followups.from_summary(meeting, summary)
        item, = followups.items(self.root)
        self.assertEqual((item["state"], item["start"]), ("open", 24))
        followups.change(self.root, item["id"], 0, "active", "固件已统一，等待复测", "张工", "2027-01-02", "meeting-2")
        with self.assertRaises(ValueError):
            followups.change(self.root, item["id"], 0, "closed", "旧版本")
        with self.assertRaises(ValueError):
            followups.change(self.root, item["id"], 1, "closed", "   ")
        followups.change(self.root, item["id"], 1, "closed", "统一条件后差异消失")
        followups.from_summary(meeting, summary)
        item, = followups.items(self.root)
        self.assertEqual(item["state"], "closed")
        self.assertEqual([u["session"] for u in item["updates"]], ["meeting-2", ""])
        meeting.rename(self.root / ".trash")
        self.assertEqual(followups.items(self.root), [])

    def test_import_and_index_with_exclusion_and_restart(self):
        wiki = MeetingWiki(self.root)
        text = "供应商复测\n统一温度后差异消失。"
        sid = wiki.import_material("项目邮件", text, "邮件")
        self.assertEqual(wiki.import_material("项目邮件", text, "邮件"), sid)
        self.assertEqual(wiki.mode, "off")
        self.assertEqual(MeetingWiki(self.root).material(sid)["body"], text)
        with self.assertRaises(ValueError):
            wiki.material("../settings")
        with self.assertRaises(ValueError):
            wiki.import_material("x", "\x00binary", "资料")
        wiki.brain.exe = None
        wiki.set_mode("local")
        with patch("meeting_wiki.LLMClient.chat", side_effect=AssertionError("local index called AI")):
            wiki.update({})
        hit = wiki.search("统一温度")[0]
        self.assertEqual((hit["session_id"], hit["paragraph"]), (sid, 2))
        self.assertIn("段落 2", wiki.context("统一温度"))
        wiki.set_mode("local", [sid])
        self.assertFalse(wiki.search("统一温度"))
        self.assertEqual(wiki.material(sid)["title"], "项目邮件")
