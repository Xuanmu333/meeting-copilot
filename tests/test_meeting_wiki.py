import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from meeting_wiki import MeetingWiki, learn, live_question, rerank_evidence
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
        self.assertIn("变化", (self.w.store / "pages" / (synthesis["key"] + ".md")).read_text(encoding="utf-8"))
        calls = len(self.model.calls)
        self.w.update({})
        self.assertEqual(calls, len(self.model.calls))
        self.assertTrue(all(not e.get("synthesis") for e in self.w.search("低温", ids=["01"])))
        (self.root / "02").rename(self.root / ".trash-02")
        self.assertFalse(any(e.get("synthesis") for e in self.w.search("低温")))
        self.w.update({})
        self.assertNotIn("变化", (self.w.store / "pages" / (synthesis["key"] + ".md")).read_text(encoding="utf-8"))
        self.meeting("01", "修订：低温复测通过")
        self.w.update({})
        self.assertIn("修订", self.w.context("低温"))
        self.assertEqual(sum("本次发言" in c for c in self.model.calls), 3)

    def test_deleted_meeting_stops_remaining_batches(self):
        self.meeting("01", "首段")
        path = self.root / "01" / "transcript.json"
        path.write_text(json.dumps({"utterances": [{"text": "复测" * 100}] * 3}), encoding="utf-8")
        self.model.max_input_chars = 1200
        self.w.set_mode("learn")

        def delete_during_first_request(*args, **kwargs):
            if (self.root / "01").exists():
                (self.root / "01").rename(self.root / ".trash-01")
            return '{"cards":[]}'

        with patch.object(self.model, "chat", side_effect=delete_during_first_request) as chat:
            self.w.update({})
        self.assertEqual(chat.call_count, 1)
        self.assertFalse(self.w.search())

    def test_failed_model_switch_does_not_hide_previous_cached_cards(self):
        self.meeting("01", "低温复测已通过")
        self.w.set_mode("learn")
        self.w.update({})
        self.assertEqual(len(self.w.search(kind="case")), 1)
        with patch.object(self.model, "model", "other"), patch.object(self.model, "chat", side_effect=RuntimeError):
            self.w.update({})
        self.w.update({})
        self.assertEqual(len(self.model.calls), 1)
        self.assertEqual(len(self.w.search(kind="case")), 1)
        self.assertFalse(self.w.note)

    def test_chat_history_expires_after_source_deletion(self):
        import server
        self.meeting("01", "低温复测")
        self.meeting("02", "低温复测记录")
        self.w.set_mode("local")
        self.w.update({})
        handler = Mock()
        handler.server.wiki.return_value = self.w
        handler._json.side_effect = lambda result: result
        history = [{"role": "assistant", "content": "旧记录"}]
        body = {"question": "低温复测", "scope": self.w.status({})["scope"], "history": history}
        with patch.object(server.APP, "cfg", {}), patch("insights.ask", return_value="回答") as ask:
            server.Handler._api_post(handler, "/api/kb/ask", body)
            self.assertEqual(ask.call_args.args[-1], history)
            server.Handler._api_post(handler, "/api/kb/ask", dict(body, session_ids=["01"]))
            self.assertFalse(ask.call_args.args[-1])
            with patch.object(server.APP, "cfg", {"llm": {"model": "other"}}):
                server.Handler._api_post(handler, "/api/kb/ask", body)
                self.assertFalse(ask.call_args.args[-1])
            (self.root / "02").rename(self.root / ".trash-02")
            result = server.Handler._api_post(handler, "/api/kb/ask", body)
            self.assertFalse(ask.call_args.args[-1])
            self.assertEqual(result["scope"], self.w.status({})["scope"])
            self.assertNotEqual(result["scope"], body["scope"])
            ask.side_effect = lambda *_: (self.root / "01").rename(self.root / ".trash-01")
            server.Handler._api_post(handler, "/api/kb/ask", body)
            handler._err.assert_called_once()

    def test_live_references_follow_discussion_and_respect_scope(self):
        self.meeting("old", "低温复测时固件版本需要统一到 V3。")
        self.meeting("live", "低温复测固件版本已经统一。")
        doc = self.w.import_material("采购邮件", "项目进展\n电池交期已提前到周三。", "邮件")
        query = ["低温复测的固件版本怎么选？"]
        self.assertEqual(self.w.live_references(query, "live"), [])
        self.w.set_mode("local")
        self.w.update({})
        hits = self.w.live_references(query, "live")
        self.assertEqual([h["sources"][0]["id"] for h in hits], ["old"])
        self.assertEqual(hits[0]["sources"][0]["start"], 18)
        query.append("电池交期是几号？")
        hits = self.w.live_references(query, "live")
        self.assertEqual([h["sources"][0]["id"] for h in hits], [doc])
        self.assertEqual(hits[0]["sources"][0]["paragraph"], 2)
        self.w.set_mode("local", [doc])
        self.assertEqual(self.w.live_references(query, "live"), [])
        self.assertFalse(self.model.calls)

    def test_live_references_prefer_cases_and_skip_noise(self):
        self.meeting("old", "低温复测已通过")
        self.meeting("question", "低温复测能通过吗？")
        self.w.set_mode("learn")
        self.w.update({})
        calls = len(self.model.calls)
        hits = self.w.live_references(["低温复测结果如何？"], "live")
        self.assertEqual([h["kind"] for h in hits], ["case"])
        self.assertEqual(hits[0]["sources"][0]["id"], "old")
        self.assertEqual(len(self.model.calls), calls)
        for text in ("", "？", "大家好", "讨论一下运输成本", "关闭条件"):
            self.assertEqual(self.w.live_references([text], "live"), [])

    def test_live_answer_uses_contextual_question_then_cited_source(self):
        import server
        sid = self.w.import_material("测试邮件", "低温复测统一使用固件 V3。", "邮件")
        self.w.set_mode("local")
        self.w.update({})
        session = server.LiveSession({}, title="评审", sys_id=None, mic_id=None, out_root=str(self.root))
        session.wiki = self.w
        for text in ["低温复测有过波动。", "要排查环境差异。", "先看温度。", "还有固件。", "用哪一版？"]:
            session._add_utterance({"text": text, "speaker": "A"})
        question = "低温复测统一用哪个固件版本？"
        model = Mock(enabled=True, max_input_chars=3000)
        model.chat.return_value = json.dumps({"general_questions": [], "knowledge_question": question})
        handler = Mock()
        handler.server.wiki.return_value = self.w
        handler._json.side_effect = lambda value: value

        def lookup():
            return server.Handler._api_post(handler, "/api/session/references", {"session_id": session.session_id})

        with patch.object(server.APP, "session", session), patch("common.LLMClient", return_value=model):
            before = lookup()
            session._run_insights("")
            with patch.object(self.w, "search", wraps=self.w.search) as search:
                result = lookup()
            search.assert_called_once()
            self.assertEqual(search.call_args.args, (question,))
            self.assertTrue(callable(search.call_args.kwargs["accept"]))
            self.assertEqual(result["count"], before["count"])
            self.assertEqual(result["question"], question)
            self.assertEqual(result["hits"][0]["text"], "低温复测统一使用固件 V3。")
            self.assertEqual(result["hits"][0]["sources"][0]["id"], sid)
            self.w.set_mode("local", [sid])
            self.assertEqual(lookup()["hits"], [])
            session._add_utterance({"text": "电池交期是几号？", "speaker": "B"})
            self.assertEqual(lookup()["question"], "电池交期是几号？")
            self.w.set_mode("off")
            self.assertEqual(lookup()["question"], "")
        model.chat.assert_called_once()
        sent = json.loads(model.chat.call_args.args[0][-1]["content"])
        self.assertIn("低温复测", sent["transcript"])
        self.assertNotIn("V3", str(sent))

    def test_live_question_local_fallback_and_no_topic(self):
        self.assertFalse(live_question(["好的，谢谢！", "？"]))
        self.assertIn("固件版本", live_question(["固件版本需要统一。", "上次有进展吗？"]))
        self.assertIn("固件版本", live_question(["固件版本需要统一。", "张工，上次那个问题解决了吗？"]))
        self.assertIn("Battery delivery", live_question(["Battery delivery moved to Friday."]))
        self.assertEqual(live_question(["低温复测通过了吗？"], "运费是多少？"), "低温复测通过了吗？")
        question = "DVT 样机何时交付？"
        self.assertEqual(live_question(["DVT 样机交付", "好的。"], question, 1), question)
        self.assertEqual(live_question(["DVT 样机交付", "DVT 电池的温升如何？"], question, 1), "DVT 电池的温升如何？")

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

    def test_purge_while_disabled_removes_derived_pages_without_calling_model(self):
        self.meeting("01", "低温问题一")
        self.meeting("02", "低温问题二")
        self.w.set_mode("learn")
        self.w.update({})
        self.w.set_mode("off")
        (self.root / "01").rename(self.root / ".trash-01")
        calls = len(self.model.calls)
        self.w.forget_trashed(["01-123456"])
        self.assertEqual(len(self.model.calls), calls)
        pages = list((self.w.store / "pages").glob("*.md"))
        self.assertEqual(len(pages), 1)
        self.assertIn("低温问题二", pages[0].read_text(encoding="utf-8"))
        self.assertEqual(len(list((self.w.store / "cache").glob("*.json"))), 1)
        self.assertFalse(list((self.w.store / "synthesis").glob("*.json")))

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

    def test_naming_a_mic_speaker_only_relearns_the_changed_source(self):
        self.meeting("01", "先固定固件版本再改变温度")
        self.meeting("02", "已核对验收标准")
        path = self.root / "01" / "transcript.json"
        path.write_text(json.dumps({"utterances": [
            {"speaker": "Mic A", "text": "先固定固件版本再改变温度"}]}), encoding="utf-8")
        self.w.set_mode("learn")
        self.w.update({})
        self.assertEqual(self.w.status({})["learning"]["counts"]["person"], 1)
        self.assertFalse(self.w.search(kind="person", ids=["01"]))
        meta = path.with_name("session.json")
        meta.write_text(json.dumps({"speaker_names": {"Mic A": "张工"}}), encoding="utf-8")
        self.w.update({})
        self.w.update({})
        self.assertEqual(sum("本次发言" in c for c in self.model.calls), 3)
        self.assertEqual(self.w.status({})["learning"]["counts"]["person"], 2)
        self.assertEqual(self.w.search(kind="person", ids=["01"])[0]["speaker"], "张工")

    def test_uncertain_speaker_and_bad_refs(self):
        for label in ("远端?", "Mic ?", "Mic A", "Mic 27", "Speaker A", "Me"):
            cards = learn(self.model, [{"speaker": label, "text": "结果待定"}], [], lambda: True)
            self.assertEqual([c["kind"] for c in cards], ["case", "question"])
        named = learn(self.model, [{"speaker": "Michelle", "text": "先核对样机"}], [], lambda: True)
        self.assertEqual(named[-1]["person"], "Michelle")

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
