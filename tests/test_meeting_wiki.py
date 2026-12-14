import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from meeting_wiki import MeetingWiki, learn, rerank_evidence
from common import LLMClient


class LocalModel:
    enabled = True
    model = "test"
    base_url = "loopback"
    max_input_chars = 6000

    def __init__(self):
        self.calls = []

    def chat(self, messages, **opts):
        body = json.loads(messages[-1]["content"])
        self.calls.append(body)
        if "材料" in body:
            return json.dumps({"claims": [{"type": "变化", "text": "第二次复测已有结果", "refs": [1, 2]}]})
        return json.dumps({"cards": [
            {"kind": "case", "topic": "低温复测", "text": body["本次发言"], "refs": [1]},
            {"kind": "question", "topic": "关闭条件", "text": "检查验收依据", "refs": [1]},
            {"kind": "person", "topic": "先验证", "text": "核对样机", "refs": [1]},
            {"kind": "case", "topic": "错误来源", "text": "无依据", "refs": [999]},
        ]})


class WikiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.w = MeetingWiki(self.root)
        self.w.brain.exe = None
        self.model = LocalModel()
        self.client = patch("meeting_wiki.LLMClient", return_value=self.model)
        self.client.start()
        self.addCleanup(self.client.stop)

    def meeting(self, sid, sentence):
        d = self.root / sid
        d.mkdir(exist_ok=True)
        (d / "session.json").write_text(json.dumps({"title": sid, "started_at": sid}))
        (d / "transcript.json").write_text(json.dumps({"utterances": [
            {"start": 18, "speaker": "林言", "text": sentence}]}))

    def test_incremental_synthesis_and_expiry(self):
        self.meeting("01", "上次的低温复测还没有结果")
        self.w.set_mode("learn")
        self.w.update({})
        self.assertEqual(len(self.model.calls), 1)
        self.meeting("02", "低温复测符合验收标准")
        self.w.update({})
        self.assertEqual(sum("本次发言" in c for c in self.model.calls), 2)
        hits = self.w.search("低温", "case")
        synthesis = next(h for h in hits if h.get("synthesis"))
        self.assertEqual(set(synthesis["depends"]), {"01", "02"})
        self.assertEqual({r["session_id"] for r in synthesis["evidence"]}, {"01", "02"})
        self.assertIn("变化", (self.w.store / "pages" / (synthesis["key"] + ".md")).read_text())
        calls = len(self.model.calls)
        self.w.update({})
        self.assertEqual(calls, len(self.model.calls))
        self.assertTrue(all(not e.get("synthesis") for e in self.w.search("低温", ids=["01"])))
        (self.root / "02").rename(self.root / ".trash-02")
        self.assertFalse(any(e.get("synthesis") for e in self.w.search("低温")))
        self.w.update({})
        self.assertNotIn("变化", (self.w.store / "pages" / (synthesis["key"] + ".md")).read_text())
        self.meeting("01", "修订：低温复测通过")
        self.w.update({})
        self.assertIn("修订", self.w.context("低温"))
        self.assertEqual(sum("本次发言" in c for c in self.model.calls), 3)

    def test_live_review_reuses_new_question_methods_with_their_sources(self):
        self.meeting("01", "复测采用什么关闭条件？")
        self.w.set_mode("learn")
        self.w.update({})
        self.assertIn("检查验收依据", self.w.context("关闭条件", for_review=True))
        self.meeting("02", "还需要明确关闭条件和期限")
        self.w.update({})
        context = self.w.context("关闭条件", for_review=True)
        self.assertIn("《02》", context)
        self.w.set_mode("learn", ["02"])
        self.assertNotIn("《02》", self.w.context("关闭条件", for_review=True))

    def test_local_mode_and_switch_off(self):
        self.meeting("one", "关键路径")
        self.w.update({})
        self.assertFalse(self.w.store.exists())
        self.w.set_mode("local")
        self.w.update({})
        self.assertFalse(self.model.calls)
        self.assertEqual(self.w.search("关键路径")[0]["start"], 18)
        self.w.set_mode("off")
        self.assertFalse(self.w.search("关键路径"))

    def test_progress_uses_current_model_sources_and_persisted_evidence(self):
        self.meeting("one", "验证后关闭")
        self.meeting("two", "再次复核")
        self.w.set_mode("learn")
        self.w.update({})
        learning = MeetingWiki(self.root).status({})["learning"]
        self.assertEqual((learning["completed"], learning["total"]), (2, 2))
        self.assertEqual(learning["counts"], {"person": 2, "question": 2, "case": 2})
        self.assertTrue(learning["last_success"])
        self.w.set_mode("learn", excluded=["one"])
        self.assertEqual(self.w.status({})["learning"]["counts"]["case"], 1)
        self.model.model = "another"
        self.assertEqual(self.w.status({})["learning"]["completed"], 0)
        self.model.enabled = False
        self.assertEqual(self.w.status({})["learning"]["state"], "Waiting for AI model setup")

    def test_successful_empty_extraction_counts_as_completed(self):
        self.meeting("one", "你好")
        self.w.set_mode("learn")
        with patch.object(self.model, "chat", return_value='{"cards": []}'):
            self.w.update({})
        progress = self.w.status({})["learning"]
        self.assertEqual(progress["completed"], 1)
        self.assertFalse(any(progress["counts"].values()))

    def test_uncertain_speaker_and_bad_refs(self):
        cards = learn(self.model, [{"speaker": "远端?", "text": "结果待定"}], [], lambda: True)
        self.assertEqual([c["kind"] for c in cards], ["case", "question"])

    def test_reranker_validates_model_indices_and_preserves_rest(self):
        self.w.brain.reranker = "rerank"
        rows = [{"topic": "主题", "text": str(n)} for n in range(3)]
        with patch("meeting_wiki.loopback_json", return_value={"results": [{"index": 2}, {"index": 0}]}):
            self.assertEqual(rerank_evidence("问", rows, self.w.brain), [rows[2], rows[0], rows[1]])
        with patch("meeting_wiki.loopback_json", return_value={"results": [{"index": 9}]}):
            self.assertEqual(rerank_evidence("问", rows, self.w.brain), rows)

    def test_local_ollama_needs_no_external_key(self):
        self.assertTrue(LLMClient({"llm": {"base_url": "http://127.0.0.1:11434/v1", "model": "demo"}}).enabled)
        self.assertFalse(LLMClient({"llm": {"base_url": "https://example.invalid/v1", "model": "demo"}}).enabled)
