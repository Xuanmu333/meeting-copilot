import tempfile
import unittest
from unittest.mock import Mock, patch

from meeting_wiki import MeetingWiki


class ProjectAnswers(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.w = MeetingWiki(root.name)
        self.w.brain.exe = None
        self.w.set_mode("local")

    def add(self, title, text):
        return self.w.import_material(title, text, "邮件")

    def test_scope_before_rank_even_when_other_projects_dominate(self):
        good = self.add("Atlas 项目", "低温复测使用固件版本 V3。")
        for i in range(20):
            self.add(f"Atlas-X 项目 {i}", "低温复测统一用哪个固件版本？答案 V7。")
        self.add("旧邮件", "低温复测使用固件版本 V4。")
        self.w.update({})
        result = self.w.live_references(["刚才讨论的是 Atlas 项目", "低温复测统一用哪个固件版本？"], "live")
        self.assertEqual([r["sources"][0]["id"] for r in result], [good])

    def test_project_alone_cannot_match_or_fall_back_to_other_project(self):
        self.add("Project Atlas", "Atlas 电池供应商已确定。")
        self.add("Project Orion", "Orion 样机交付是周三。")
        self.w.update({})
        self.assertFalse(self.w.live_references(["Atlas 项目样机交付时间？"], "live"))
        self.assertFalse(self.w.live_references(["Nova 项目样机交付时间？"], "live"))
        self.assertFalse(self.w.live_references(["样机交付时间？"], "live"))

    def test_project_switch_ignores_stale_summary_and_conflicting_conditions(self):
        self.add("Project Atlas", "EVT 低温复测已通过。")
        self.add("Project Orion", "DVT 低温复测已通过。")
        self.add("会议记录", "Orion 项目\nEVT 低温复测未通过。\nAtlas 项目\nEVT 低温复测已通过。")
        self.w.update({})
        r = self.w.live_answer(["Atlas 项目 EVT 低温复测", "切到 Orion 项目", "EVT 低温复测通过了吗？"],
                               "live", title="Atlas 项目周会", summary="Atlas 项目 EVT 低温复测通过了吗？", newer=2)
        self.assertEqual(r["project"], "Orion")
        self.assertNotIn("Atlas", r["question"])
        self.assertEqual([a["text"] for a in r["hits"]], ["EVT 低温复测未通过。"])

    def test_manual_label_persists_and_ambiguous_project_abstains(self):
        sid = self.add("供应商邮件", "电池交期已提前到周三。")
        self.w.set_mode("local", projects={sid: "岚山"})
        self.w.set_mode("local", excluded=[])
        self.w.update({})
        self.assertEqual(MeetingWiki(self.w.root).policy["projects"], {sid: "岚山"})
        q = ["电池交期是几号？"]
        self.assertEqual(self.w.live_answer(q, "live", project="岚山")["status"], "matched")
        self.assertFalse(self.w.live_answer(q, "live", project="其他")["hits"])
        self.assertEqual(self.w.live_answer(["Atlas 项目和 Orion 项目电池交期？"], "live")["status"], "ambiguous")
        self.w.set_mode("local", projects={})
        self.assertFalse(self.w.live_answer(q, "live", project="岚山")["hits"])
        with self.assertRaises(ValueError):
            self.w.set_mode("local", projects={sid: "a"*65})

    def test_recent_stage_and_project_constrain_short_followups(self):
        self.add("Atlas 项目", "EVT 低温复测已通过。\nDVT 低温复测未通过。")
        self.add("Orion 项目", "EVT 低温复测未通过。")
        self.w.update({})
        for question in ("低温复测通过了吗？", "通过了吗？"):
            answer = self.w.live_answer(["Orion 项目 DVT 低温复测", "Atlas 项目 EVT 低温复测", question], "live")
            self.assertEqual([hit["text"] for hit in answer["hits"]], ["EVT 低温复测已通过。"])

    def test_pinned_document_cannot_supply_other_project_excerpt(self):
        self.add("Orion 项目", "样机交付已经确认。")
        sid = self.add("Atlas 周会", "Orion 低温复测未通过。")
        self.w.set_mode("local", projects={sid: "Atlas"})
        self.w.update({})
        self.assertFalse(self.w.live_references(["Atlas 项目低温复测通过了吗？"], "live"))

    def test_revoke_source_during_retrieval_blocks_verification(self):
        sid = self.add("Atlas 项目", "低温复测已通过。")
        self.w.set_mode("learn")
        self.w.update({})
        model = Mock(enabled=True, max_input_chars=4000)
        original = self.w.search
        def revoke(*args, **kwargs):
            results = original(*args, **kwargs)
            self.w.set_mode("learn", excluded=[sid])
            return results
        with patch.object(self.w, "search", side_effect=revoke):
            answer = self.w.live_answer(["Atlas 项目低温复测通过了吗？"], "live", client=model)
        self.assertFalse(answer["hits"])
        model.chat.assert_not_called()

    def test_conflicts_and_wrong_versions_are_not_a_single_answer(self):
        self.add("A 项目一", "低温复测固件版本 V2 已通过。")
        self.add("A 项目二", "低温复测固件版本 V2 未通过。")
        self.w.update({})
        self.assertEqual(self.w.live_answer(["低温复测固件版本 V2 通过了吗？"], "live", project="A")["status"], "conflict")
        self.assertFalse(self.w.live_answer(["低温复测固件版本 V3 通过了吗？"], "live", project="A")["hits"])

    def test_negative_temperature_cannot_match_positive_temperature(self):
        self.add("Atlas 项目", "20°C 低温复测已通过。\n-20℃ 低温复测未通过。")
        self.w.update({})
        for temp in ("零下 20 度", "负20摄氏度", "−20°C"):
            answers = self.w.live_references([f"Atlas 项目{temp}低温复测通过了吗？"], "live")
            self.assertEqual([a["text"] for a in answers], ["-20℃ 低温复测未通过。"])

    def test_conflict_shows_both_sides_even_if_negative_is_ranked_last(self):
        self.add("Atlas 项目", "低温复测已通过。\n低温复测通过了。\n低温复测已通过验收。\n低温复测没有通过。")
        self.w.update({})
        answer = self.w.live_answer(["Atlas 项目低温复测通过了吗？"], "live")
        self.assertEqual(answer["status"], "conflict")
        excerpts = {hit["text"] for hit in answer["hits"]}
        self.assertEqual(len(excerpts), 2)
        self.assertIn("低温复测没有通过。", excerpts)

    def test_switching_models_stops_before_another_batch(self):
        self.add("Atlas 项目", "低温复测已通过。" * 50 + "\n" + "补充测试。" * 50)
        self.w.set_mode("learn")
        model = Mock(enabled=True, model="test", base_url="local", max_input_chars=1200)
        model.chat.return_value = '{"cards":[]}'
        with patch("meeting_wiki.LLMClient", return_value=model):
            self.w.update({}, current=lambda: not model.chat.called)
        self.assertEqual(model.chat.call_count, 1)
        self.assertEqual(self.w.activity()["state"], "retry")

    def test_changing_project_only_regroups_existing_knowledge(self):
        sid = self.add("复测邮件", "低温复测已通过。")
        self.add("Orion 项目", "低温复测未通过。")
        model = Mock(enabled=True, model="test", base_url="local", max_input_chars=6000)
        model.chat.return_value = '{"cards":[{"kind":"case","topic":"低温","text":"复测状态","refs":[1]}]}'
        with patch("meeting_wiki.LLMClient", return_value=model):
            for project in ("Atlas", "Nova"):
                self.w.set_mode("learn", projects={sid: project})
                self.w.update({})
                self.assertEqual(model.chat.call_count, 2)
                self.assertEqual({e["topic"] for e in self.w.entries if e["kind"] == "case"},
                                 {project + " · 低温", "Orion · 低温"})

    def test_verification_uses_only_scoped_quotes_and_rejects_invented_ids(self):
        self.add("Atlas 项目", "低温复测统一使用固件 V3。")
        self.add("Orion 项目", "低温复测统一使用固件 V8。")
        self.w.set_mode("learn")
        self.w.update({})
        model = Mock(enabled=True, max_input_chars=4000)
        model.chat.side_effect = ['{"status":"matched","ids":[1],"answer":"V9"}',
                                  '{"status":"matched","ids":[99]}', RuntimeError("unavailable")]
        def query():
            return self.w.live_answer(["低温复测统一用什么固件？"], "live", title="Atlas 项目周会", client=model)
        self.assertEqual(query()["hits"][0]["text"], "低温复测统一使用固件 V3。")
        self.assertNotIn("V8", str(model.chat.call_args))
        self.assertEqual(query()["status"], "unverified")
        self.assertEqual(query()["status"], "unverified")
        self.w.set_mode("local")
        self.w.update({})
        self.assertTrue(query()["hits"])
        self.assertEqual(model.chat.call_count, 3)

    def test_learning_observable_retry_and_reuse(self):
        sid = self.add("Atlas 项目", "低温复测已通过。")
        self.w.set_mode("learn")
        self.w.queue(sid, "Atlas 项目")
        self.assertEqual(self.w.activity()["state"], "queued")
        model = Mock(enabled=True, model="test", base_url="local", max_input_chars=6000)
        observed = []
        def learn(*args, **kwargs):
            observed.append(self.w.activity())
            if len(observed) == 1:
                raise RuntimeError("offline")
            return '{"cards":[]}'
        model.chat.side_effect = learn
        with patch("meeting_wiki.LLMClient", return_value=model):
            self.w.update({})
            self.assertEqual(self.w.activity()["state"], "retry")
            self.w.update({})
            self.assertEqual(self.w.activity()["state"], "done")
            self.assertEqual(self.w.activity()["counts"], {"question": 0, "case": 0, "person": 0})
            self.assertEqual(observed[-1]["state"], "learning")
            self.assertEqual(observed[-1]["session_id"], sid)
            self.w.update({})
            restarted = MeetingWiki(self.w.root)
            restarted.brain.exe = None
            restarted.update({})
            self.assertEqual(model.chat.call_count, 2)
            self.assertEqual(restarted.status({})["learning"]["completed"], 1)
            self.assertEqual(restarted.status({})["learning"]["without_cards"], 1)
