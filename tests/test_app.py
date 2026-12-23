# -*- coding: utf-8 -*-
"""端到端与单元测试：覆盖配置、音频工具、纪要解析、跨平台适配及全部 HTTP API。"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import app as app_mod
import common
import insights
import llm_providers
import server
import transcribe
import voice_record


def _make_wav_bytes(seconds: float = 0.5, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    t = np.arange(int(sr * seconds)) / sr
    pcm = (0.1 * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class FakeLLM:
    def __init__(self, reply: str):
        self.enabled = True
        self.max_input_chars = 24000
        self.reply = reply
        self.calls: list[list[dict]] = []

    def chat(self, messages, **_kwargs) -> str:
        self.calls.append(messages)
        return self.reply


class UnitTests(unittest.TestCase):
    def test_unused_legacy_gateway_opens_with_a_preset(self):
        sample = {"base_url": "https://your-gateway.example.com/v1", "model": "your-model", "api_key": ""}
        with patch.dict(os.environ, {}, clear=True):
            loaded = dict(sample)
            llm_providers.apply_environment(loaded)
            self.assertEqual((loaded["provider"], loaded["model"]), ("qwen", ""))
            llm_providers.select_connection(sample, {"provider": "gemini"})
            self.assertEqual(sample["model"], "")
            self.assertEqual(sample["base_url"], llm_providers.PROVIDERS["gemini"][1])
            self.assertEqual(llm_providers.public_catalog(sample)["custom"]["base_url"], "")
        with patch.dict(os.environ, {"LLM_BASE_URL": "https://office.invalid/v1", "LLM_MODEL": "internal"}, clear=True):
            old = {}
            llm_providers.apply_environment(old)
            self.assertEqual((old.get("provider", "custom"), old["model"]), ("custom", "internal"))

    def test_claude_native_request_and_text_response(self):
        config = {}
        llm_providers.select_connection(config, {"provider": "anthropic", "model": "user-entered-id", "api_key": "YOUR_API_KEY_HERE"})
        client = common.LLMClient({"llm": config})
        response = {"content": [{"type": "text", "text": "已连接"}]}
        with patch.object(client.opener, "open", return_value=io.BytesIO(json.dumps(response).encode())) as post:
            answer = client.chat([{"role": "system", "content": "简洁"}, {"role": "user", "content": "测试"}])
        self.assertEqual(answer, "已连接")
        req = post.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.anthropic.com/v1/messages")
        self.assertIn("X-api-key", req.headers)
        self.assertNotIn("Authorization", req.headers)
        payload = json.loads(req.data)
        self.assertEqual(payload["model"], "user-entered-id")
        self.assertEqual(payload["system"], "简洁")
        self.assertEqual(payload["messages"], [{"role": "user", "content": "测试"}])

    def test_review_questions_follow_recent_transcript_and_selected_scope(self):
        llm = FakeLLM(json.dumps({"general_questions": [" 一？ ", "一？", "二？", "三？", "四？", "五？", "六？"],
                                  "topic_questions": ["如何验证？"]}, ensure_ascii=False))
        utterances = [{"speaker": "主持人", "text": f"第{i}段发言"} for i in range(130)]
        report = insights.live_insights(llm, utterances, topic="验证证据")
        payload = json.loads(llm.calls[-1][-1]["content"])
        self.assertEqual(payload["scope"], "验证证据")
        self.assertIn("第129段发言", payload["transcript"])
        self.assertNotIn("第0段发言", payload["transcript"])
        self.assertEqual(report["general_questions"], ["一？", "二？", "三？", "四？", "五？"])
        self.assertEqual(report["topic_questions"], ["如何验证？"])
        self.assertEqual(insights.live_insights(llm, utterances)["topic_questions"], [])
        llm.reply = "invalid"
        with self.assertRaises(ValueError):
            insights.live_insights(llm, utterances)
        llm.enabled = False
        self.assertFalse(insights.live_insights(llm, utterances)["general_questions"])

    def test_automatic_topic_and_learned_methods_without_a_preset(self):
        llm = FakeLLM(json.dumps({"detected_topic": "库存覆盖", "general_questions": [],
                                  "topic_questions": ["现货能覆盖几天？"]}))
        rows = [{"speaker": "采购", "text": "供应商的库存快用完了"}]
        result = insights.live_insights(llm, rows)
        instruction, material = llm.calls[-1]
        self.assertEqual(instruction["content"], insights.LIVE_PROMPT.format(limit=6))
        self.assertEqual(json.loads(material["content"])["history"], "")
        self.assertEqual(result["detected_topic"], "库存覆盖")
        self.assertEqual(result["topic_questions"], ["现货能覆盖几天？"])
        scoped = insights.live_insights(llm, rows, topic="交付", knowledge="上次复盘发现应核实实物库存")
        self.assertEqual(scoped["detected_topic"], "")
        self.assertEqual(llm.calls[-1][0], instruction)
        payload = json.loads(llm.calls[-1][1]["content"])
        self.assertEqual(payload["history"], "上次复盘发现应核实实物库存")
        self.assertEqual(payload["scope"], "交付")

    def test_change_review_topic_while_previous_request_is_running(self):
        session = server.LiveSession({}, title="评审", sys_id=None, mic_id=None, out_root="")
        self.assertFalse(session.refresh_insights("进度"))
        self.assertEqual(session.review_topic, "进度")
        session.utterances = [{"speaker": "A", "text": "样机将在周五送达"}]
        session.name_map = {"A": "主持人"}
        jobs = []
        def queue_job(*, target, args, daemon):
            return Mock(start=lambda: jobs.append(lambda: target(*args)))
        def generate(client, utterances, *, topic, **kwargs):
            self.assertEqual(utterances[0]["speaker"], "主持人")
            return {"general_questions": ["谁跟进？"], "topic_questions": [topic]}
        with patch("session_manager.threading.Thread", side_effect=queue_job), \
                patch("common.LLMClient", return_value=Mock(enabled=True)), \
                patch("insights.live_insights", side_effect=generate):
            self.assertTrue(session.refresh_insights())
            self.assertFalse(session.refresh_insights("验证"))
            jobs.pop(0)()
            self.assertEqual(session.insights["topic_questions"], [])
            jobs.pop(0)()
        self.assertEqual(session.insights["topic_questions"], ["验证"])
        self.assertFalse(session._insights_running)

    def test_review_retries_with_shorter_context_and_questions_only(self):
        client = FakeLLM("")
        client.chat = Mock(side_effect=[RuntimeError("HTTP 400: context length exceeded"),
            '{"general_questions":["交付日期？"],"detected_topic":"交付"}'])
        rows = [{"text":"历史内容"*5000+"最新内容"}]
        result = insights.live_insights(client, rows, knowledge="资料"*3000)
        self.assertEqual(result["general_questions"], ["交付日期？"])
        self.assertEqual(result["topic_questions"], [])
        first, second = [call.args[0] for call in client.chat.call_args_list]
        self.assertNotIn('"actions"', first[0]["content"])
        self.assertLess(len(second[-1]["content"]), len(first[-1]["content"]))
        self.assertIn("最新内容", second[-1]["content"])
        self.assertFalse(json.loads(second[-1]["content"])["history"])

    def test_review_recovers_from_invalid_response_without_retrying_auth(self):
        client = FakeLLM("")
        client.chat = Mock(side_effect=["not JSON", '{"general_questions":["谁来跟进？"]}'])
        self.assertEqual(insights.live_insights(client, [{"text":"确认责任人"}])["general_questions"], ["谁来跟进？"])
        client.chat = Mock(side_effect=RuntimeError("HTTP 401: PRIVATE_DETAIL"))
        with self.assertRaises(RuntimeError):
            insights.live_insights(client, [{"text":"确认责任人"}])
        client.chat.assert_called_once()

    def test_review_works_without_wiki_and_redacts_errors(self):
        session = server.LiveSession({}, title="test", sys_id=None, mic_id=None, out_root="")
        session.utterances = [{"text":"测试", "speaker":"A"}]
        session.wiki = Mock(policy={"mode": "learn"})
        session.wiki.context.side_effect = RuntimeError("PRIVATE_DETAIL")
        client = FakeLLM('{"general_questions":["怎么验证？"]}')
        with patch("common.LLMClient", return_value=client), self.assertLogs("session", "WARNING") as logs:
            session._run_insights("")
            self.assertEqual(session.insights["general_questions"], ["怎么验证？"])
            client.chat = Mock(side_effect=RuntimeError("HTTP 401: PRIVATE_DETAIL"))
            session._run_insights("")
            self.assertIn("401", session.review_error)
            self.assertNotIn("PRIVATE_DETAIL", session.review_error + str(logs.output))

    def test_gateway_failure_discards_private_response_and_preserves_context_signal(self):
        client = common.LLMClient({"llm":{"base_url":"http://localhost:11434/v1","model":"test"}})
        client.opener.open = Mock(side_effect=urllib.error.HTTPError(
            "http://localhost", 400, "bad request", {}, io.BytesIO(b"context too long PRIVATE_DETAIL")))
        with self.assertRaises(RuntimeError) as error:
            client.chat([])
        self.assertNotIn("PRIVATE_DETAIL", str(error.exception))
        self.assertIn("context", str(error.exception))

    def test_safe_join_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok = common.safe_join(tmp, "a", "b.txt")
            self.assertTrue(ok.startswith(os.path.abspath(tmp)))
            with self.assertRaises(ValueError):
                common.safe_join(tmp, "..", "escape.txt")

    def test_ensure_config_bootstraps_from_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.json")
            out = common.ensure_config_file(cfg_path)
            self.assertEqual(out, cfg_path)
            self.assertTrue(os.path.exists(cfg_path))
            cfg = common.load_config(cfg_path)
            self.assertEqual(cfg["asr"]["backend"], "sensevoice")

    def test_extract_json_and_unbalanced_recovery(self):
        raw = '```json\n{"overview": "ok", "topics": [{"title": "T1", "detail": "D1",}], "actions": []\n```'
        obj = insights.extract_json(raw)
        self.assertIsNotNone(obj)
        self.assertEqual(obj["overview"], "ok")
        self.assertEqual(len(obj["topics"]), 1)

    def test_structured_summary_respects_toggles(self):
        reply = json.dumps({
            "overview": "讨论上线计划",
            "topics": [{"title": "排期", "detail": "下周五上线"}],
            "actions": [{"task": "准备发布", "owner": "张三", "due": "周五", "status": "未开始"}],
            "decisions": ["按期发布"],
            "risks": ["测试时间紧"],
            "participants": [{"name": "张三", "role": "参会人", "points": ["负责发布"]}],
        }, ensure_ascii=False)
        llm = FakeLLM(reply)
        utts = [{"start": 0.0, "end": 5.0, "speaker": "张三", "text": "下周五准备发布"}]
        res = insights.structured_summary(llm, utts, auto_actions=False, auto_issues=False)
        self.assertEqual(res["actions"], [])
        self.assertEqual(res["risks"], [])
        self.assertEqual(res["decisions"], ["按期发布"])

        slides = insights.struct_to_slides_html(res, {"title": "发布评审", "started_at": "2026-12-10", "duration": 600, "speaker_count": 2})
        self.assertIn("发布评审", slides)
        self.assertIn("<!DOCTYPE html>", slides)

    def test_track_stores_gap_fields_and_mute(self):
        class DummyDev:
            name = "dummy"
        with tempfile.TemporaryDirectory() as tmp:
            tr = voice_record.Track("mic", DummyDev(), 48000, 0.1, os.path.join(tmp, "mic.wav"),
                                    gap_threshold=0.05, max_gap_fill=15.0)
            self.assertAlmostEqual(tr.gap_threshold, 0.05)
            self.assertAlmostEqual(tr.max_gap_fill, 15.0)
            self.assertFalse(tr.mute_evt.is_set())
            tr.mute_evt.set()
            self.assertTrue(tr.mute_evt.is_set())

    def test_build_utterances_handles_punct_and_pauses(self):
        segs = [{
            "start": 0.0, "end": 4.0, "text": "你好，世界",
            "words": [
                {"s": 0.0, "e": 0.5, "w": "你好"},
                {"s": 0.5, "e": 0.6, "w": "，"},
                {"s": 2.0, "e": 2.5, "w": "世界"},
            ],
        }]
        diar = [(0.0, 1.0, 0), (1.8, 3.0, 1)]
        utts = transcribe.build_utterances(
            segs, diar, {0: "远端A", 1: "远端B"}, "远端?",
            pauses=[{"start_seconds": 1.9, "end_seconds": 2.6}],
        )
        self.assertEqual(len(utts), 1)
        self.assertEqual(utts[0]["speaker"], "远端A")
        self.assertEqual(utts[0]["text"], "你好，")

    def test_cross_platform_app_helpers(self):
        sw, sh = app_mod.screen_dip()
        self.assertGreater(sw, 0)
        self.assertGreater(sh, 0)
        if sys.platform != "win32":
            self.assertEqual(app_mod.find_app_window(), 0)


class ServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_path = os.path.join(self.tmp.name, "config.json")
        self.rec_dir = os.path.join(self.tmp.name, "recordings")
        os.makedirs(self.rec_dir, exist_ok=True)
        with open(os.path.join(ROOT, "config.example.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["audio"]["output_dir"] = self.rec_dir
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)

        self._orig_env = os.environ.get("VOICE_RECORD_CONFIG")
        os.environ["VOICE_RECORD_CONFIG"] = self.cfg_path
        server.APP.cfg = common.load_config(self.cfg_path)
        server.APP.session = None
        server.APP.jobs.clear()

        self.port = server.free_port(18765)
        self.httpd = server.serve(self.port)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._orig_env is None:
            os.environ.pop("VOICE_RECORD_CONFIG", None)
        else:
            os.environ["VOICE_RECORD_CONFIG"] = self._orig_env
        self.tmp.cleanup()

    def _req(self, path: str, body: dict | None = None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(self.base + path, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, r.headers, raw

    def _json(self, path: str, body: dict | None = None) -> dict:
        status, _hdrs, raw = self._req(path, body)
        self.assertEqual(status, 200)
        return json.loads(raw.decode("utf-8"))

    def test_csv_preview_merge_and_validation(self):
        def upload(data):
            req = urllib.request.Request(self.base + "/api/hotwords/preview", data=data,
                                         headers={"Content-Type": "application/octet-stream"})
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.load(r)["hotwords"]
        words = upload('\ufeff备注,热词\r\n1,"PDC, Inc."\r\n2, 张工 \r\n3,张工\r\n'.encode())
        self.assertEqual(words, ["PDC, Inc.", "张工"])
        self.assertEqual(upload("固件,,版本\n\n版本".encode("gb18030")), ["固件", "版本"])
        self.assertEqual(self._json("/api/settings")["settings"]["hotwords"], [])
        self._json("/api/settings", {"settings": {"hotwords": ["PDC", "张工"] + words}})
        self.assertEqual(common.load_config()["hotwords"], ["PDC", "张工", "PDC, Inc."])
        for data in (b"", b"hotword\n", b'"unclosed', b"abc\0", b"x"*129):
            with self.assertRaises(urllib.error.HTTPError):
                upload(data)
        self.assertEqual(common.load_config()["hotwords"], ["PDC", "张工", "PDC, Inc."])

    def test_replace_history_and_future_speech(self):
        folder = Path(self.rec_dir)/"meeting"
        folder.mkdir()
        turn = dict(speaker="温渡", start=2, end=5, text="温渡、温渡与固件")
        (folder/"transcript.json").write_text(json.dumps({"meta": {"duration": 5}, "utterances": [turn]}))
        (folder/"summary.md").write_text("manual edits")
        route = "/api/sessions/meeting/replace"
        rule = {"old": "温渡", "new": "温度", "remember": True}
        server.APP.jobs["meeting"] = {"running": True}
        with self.assertRaises(urllib.error.HTTPError):
            self._json(route, rule)
        server.APP.jobs.clear()
        for changes in ({"old": ""}, {"new": " "}, {"old": "not here"}, {"live": True}):
            with self.assertRaises(urllib.error.HTTPError):
                self._json(route, {**rule, **changes})
        self.assertFalse(common.load_config()["replacements"])
        result = self._json(route, rule)
        self.assertEqual(result["count"], 2)
        row = result["session"]["utterances"][0]
        self.assertEqual((row["text"], row["speaker"], row["start"]), ("温度、温度与固件", "温渡", 2))
        self.assertEqual(json.loads((folder/"transcript.json").read_text(encoding="utf-8"))["meta"]["duration"], 5)
        self.assertIn("温度、温度与固件", (folder/"transcript.md").read_text(encoding="utf-8"))
        self.assertEqual((folder/"summary.md").read_text(), "manual edits")

        session = server.LiveSession(common.load_config(), title="B", sys_id=None, mic_id=None, out_root=self.rec_dir)
        with patch.object(server.APP, "session", session):
            session._add_utterance(turn)
            route = "/api/sessions/" + session.session_id + "/replace"
            result = self._json(route, {"old": "固件", "new": "固件版本", "live": True})
            self.assertEqual(result["state"]["utterances"][0]["text"], "温度、温度与固件版本")
            session._add_utterance(turn)
            self.assertEqual(session._fallback_utterances()[-1]["text"], "温度、温度与固件版本")
            self.assertEqual(common.load_config()["replacements"], {"温渡": "温度"})
            self._json(route, {"old": "温度", "new": "高温", "live": True, "remember": True})
            self.assertEqual(common.load_config()["replacements"]["温度"], "高温")
            self._json("/api/settings", {"settings": {"replacements": {}}})
            session._add_utterance(turn)
            self.assertEqual(session.utterances[-1]["text"], "温渡、温渡与固件版本")
        self.assertEqual(common.replace_terms("a+aaa", {"a": "b", "b": "c", "aa": "x", "a+": r"\1"}), r"\1xb")

    def test_export_does_not_disguise_raw_transcript_as_notes(self):
        folder = Path(self.rec_dir)/"meeting"
        folder.mkdir()
        (folder/"transcript.md").write_text("private transcript")
        path = "/api/sessions/meeting/export?format=md"
        with self.assertRaises(urllib.error.HTTPError) as err:
            self._req(path)
        self.assertEqual(err.exception.code, 409)
        (folder/"summary.md").write_text("  ")
        (folder/"summary.json").write_text('{"overview":"summary only"}')
        _, headers, data = self._req(path)
        self.assertIn("summary only", data.decode())
        self.assertNotIn("private transcript", data.decode())
        self.assertIn("-notes.md", headers["Content-Disposition"])

    def test_audio_playback_ranges(self):
        folder = Path(self.rec_dir) / "long"
        folder.mkdir()
        raw = _make_wav_bytes(40)
        (folder / "sys.wav").write_bytes(raw)
        for requested, expected in [("bytes=3-8", raw[3:9]), ("bytes=100-", raw[100:]), ("bytes=-200", raw[-200:])]:
            req = urllib.request.Request(self.base + "/media/long/sys.wav", headers={"Range": requested})
            with urllib.request.urlopen(req, timeout=5) as res:
                self.assertEqual(res.status, 206)
                self.assertTrue(res.read() == expected)
                self.assertEqual(int(res.headers["Content-Length"]), len(expected))
        self.assertEqual(self._req("/media/long/sys.wav")[2], raw)

    def test_standalone_followups_retired(self):
        for url, body in [("/api/followups", None), ("/api/followups", {}), ("/api/followups/update", {})]:
            with self.assertRaises(urllib.error.HTTPError) as err:
                self._req(url, body)
            self.assertEqual(err.exception.code, 404)

    def test_live_references_without_ai(self):
        wiki = self.httpd.wiki()
        wiki.brain.exe = None
        sid = wiki.import_material("复测邮件", "温度异常已排除，固件版本仍待确认。", "邮件")
        wiki.set_mode("local")
        wiki.update({})
        session = server.LiveSession({}, title="评审", sys_id=None, mic_id=None, out_root=self.rec_dir)
        session.wiki = wiki
        session._add_utterance({"text": "固件版本确认了吗？", "speaker": "A"})
        with patch.object(server.APP, "session", session):
            request = {"session_id": session.session_id}
            result = self._json("/api/session/references", request)
            self.assertEqual(result["scope"], session.snapshot()["review"]["knowledge_scope"])
            self.assertEqual(result["hits"][0]["sources"][0]["id"], sid)
            sources = self._json("/api/wiki/sources")["meetings"]
            self.assertEqual(result["hits"][0]["depends"], {sid: sources[0]["stamp"]})
            wiki.set_mode("off")
            self.assertFalse(self._json("/api/session/references", request)["hits"])
            with self.assertRaises(urllib.error.HTTPError):
                self._json("/api/session/references", {"session_id": "other"})

    def test_wiki_scope_filters_search_qa_and_prior_chat(self):
        for sid, text in (("m1", "复测条件已确认"), ("m2", "未公开复测方案")):
            folder = Path(self.rec_dir) / sid
            folder.mkdir()
            (folder / "session.json").write_text(json.dumps({"title": sid}))
            (folder / "transcript.json").write_text(json.dumps({"utterances": [
                {"start": 23, "end": 26, "speaker": "林言", "text": text}]}))

        wiki = self.httpd.wiki()
        wiki.brain.exe = None
        initial = self._json("/api/wiki/mode", {"mode": "local"})
        self.assertTrue(all(m["included"] for m in self._json("/api/wiki/sources")["meetings"]))
        self._json("/api/wiki/mode", {"mode": "local", "excluded": ["m2"]})
        self.assertEqual([h["session_id"] for h in self._json("/api/kb/search", {"q": "复测"})["hits"]], ["m1"])

        def answer(client, question, context, history):
            self.assertIn("复测条件已确认", context)
            self.assertNotIn("未公开", context)
            self.assertFalse(history)
            return "可核对复测条件"

        with patch("insights.ask", side_effect=answer):
            reply = self._json("/api/kb/ask", {"question": "复测情况", "scope": initial["scope"],
                               "history": [{"role": "assistant", "content": "未公开复测方案"}]})
        self.assertNotEqual(initial["scope"], reply["scope"])
        self.assertEqual(reply["scope"], self._json("/api/wiki")["scope"])

    def test_static_and_bootstrap_and_settings(self):
        status, hdrs, raw = self._req("/")
        self.assertEqual(status, 200)
        self.assertIn("Meeting Copilot", raw.decode("utf-8"))

        boot = self._json("/api/bootstrap")
        self.assertTrue(boot["ok"])
        self.assertIn("platform", boot)
        self.assertIn("models", boot)
        self.assertIn("ui", boot)

        res = self._json("/api/settings", {
            "settings": {
                "llm": {"model": "test-model", "auto_actions": False, "detail": "detailed"},
                "asr": {"language": "zh", "cpu_threads": 6},
                "ui": {"font_size": 17, "auto_summary": False, "subtitle": False},
                "hotwords": ["碳基到硅基", "SenseVoice"],
            }
        })
        st = res["settings"]
        self.assertEqual(st["llm"]["model"], "test-model")
        self.assertFalse(st["llm"]["auto_actions"])
        self.assertEqual(st["llm"]["detail"], "detailed")
        self.assertEqual(st["asr"]["language"], "zh")
        self.assertEqual(st["asr"]["cpu_threads"], 6)
        self.assertEqual(st["ui"]["font_size"], 17)
        self.assertFalse(st["ui"]["auto_summary"])
        self.assertFalse(st["ui"]["subtitle"])
        self.assertEqual(st["hotwords"], ["碳基到硅基", "SenseVoice"])

    def test_provider_switch_and_draft_preview(self):
        custom = {"provider": "custom", "model": "internal", "base_url": "https://company.invalid/v1",
                  "proxy": "http://proxy.invalid:8080", "api_key": "YOUR_API_KEY_HERE"}
        def save(draft):
            return self._json("/api/settings", {"settings": {"llm": draft}})["settings"]["llm"]
        save(custom)
        state = save({"provider": "openai", "model": "gpt-4.1-mini"})
        self.assertFalse(state["has_key"])
        self.assertFalse(state["proxy"])
        self.assertNotIn("YOUR_API_KEY_HERE", json.dumps(state))
        with patch.object(server.Handler, "_llm_models", return_value={"ok": True, "models": ["internal"]}) as listing:
            self._json("/api/llm/models", {"provider": "custom"})
            self.assertEqual(listing.call_args.args[0]["model"], "internal")
            self.assertTrue(listing.call_args.args[0]["api_key"] == custom["api_key"])
        self.assertEqual(self._json("/api/settings")["settings"]["llm"]["provider"], "openai")
        state = save({"provider": "custom"})
        self.assertEqual(state["model"], "internal")
        self.assertTrue(state["has_key"])
        self.assertFalse(save({"provider": "custom", "base_url": "https://other.invalid/v1"})["has_key"])

    def test_legacy_framework_setting_is_ignored(self):
        self.assertNotIn("review_frameworks", self._json("/api/bootstrap"))
        settings = self._json("/api/settings", {"settings": {"llm": {"review_framework": "project"}}})
        self.assertNotIn("review_framework", settings["settings"]["llm"])
        with patch.object(server.LiveSession, "start"):
            result = self._json("/api/session/start", {"title": "评审", "review_framework": "project"})
            self.assertNotIn("framework", result["state"]["review"])

    def test_start_and_stop_recording_during_previous_speaker_identification(self):
        identifying, release = threading.Event(), threading.Event()
        saved = {title: threading.Event() for title in ("A", "B")}
        process = server.LiveSession._post_process

        def process_and_signal(session):
            try:
                process(session)
            finally:
                saved[session.title].set()

        durations = iter((1, 2))

        def capture(track):
            seconds = next(durations)
            Path(track.path).write_bytes(_make_wav_bytes(seconds))
            track.frames_written = seconds * track.sr

        def diarize(path, *args, **kwargs):
            with wave.open(path) as track:
                duration = track.getnframes() / track.getframerate()
            if duration == 1:
                identifying.set()
                if not release.wait(15):
                    raise RuntimeError("Second recording did not finish while A was identifying speakers")
            return [(0, duration, 0)]

        engine = Mock()
        engine.name = "test"
        engine.transcribe.side_effect = lambda audio: [
            dict(start=0, end=len(audio) / 16000, words=[], text=f"{len(audio)} samples")]
        server.APP.cfg["ui"] = {"auto_summary": False}
        device = {"id": "test", "obj": object()}
        options = {"sys_id": "test", "mic_id": "__none__", "realtime": False}
        with patch.object(voice_record, "list_devices", return_value=([device], [])), \
                patch.object(voice_record.Track, "prepare"), patch.object(voice_record.Track, "start", capture), \
                patch.object(voice_record.Track, "stop"), patch.object(transcribe, "diarize", diarize), \
                patch.object(transcribe, "create_engine", return_value=engine), \
                patch.object(server.LiveSession, "_post_process", process_and_signal):
            first = self._json("/api/session/start", dict(options, title="A"))["state"]["id"]
            self._json("/api/session/stop", {"session_id": first})
            try:
                self.assertTrue(identifying.wait(3))
                self.assertIn("Identifying speakers", self._json("/api/state")["processing"][first])
                self._json("/api/session/new", {"session_id": first})
                second = self._json("/api/session/start", dict(options, title="B"))["state"]
                self.assertNotEqual(first, second["id"])
                self.assertTrue(second["recording"])
                self.assertEqual(second["tracks"]["sys"]["seconds"], 2)
                stopped = self._json("/api/session/stop", {"session_id": second["id"]})["state"]
                self.assertFalse(stopped["recording"])
                self.assertEqual(stopped["id"], second["id"])
                self.assertIn(first, self._json("/api/state")["processing"])
            finally:
                release.set()
                self.assertTrue(saved["A"].wait(3))
            self.assertTrue(saved["B"].wait(3))
        for sid, expected in [(first, "16000 samples"), (second["id"], "32000 samples")]:
            detail = self._json("/api/sessions/" + sid)["session"]
            self.assertIsNone(detail["job"]["error"])
            self.assertEqual(detail["utterances"][0]["text"], expected)

    def test_new_recording_while_previous_notes_are_in_progress(self):
        generating, finish, saved = threading.Event(), threading.Event(), threading.Event()
        process = server.LiveSession._post_process

        def process_and_signal(session):
            try:
                process(session)
            finally:
                saved.set()

        def fake_start(session):
            session.session_id, session.session_dir = server.create_session_directory(
                session.out_root, session.session_id)
            session.recorder = Mock(tracks={})
            session._save_sidecar()

        def wait_for_notes(client, rows, **kwargs):
            generating.set()
            if not finish.wait(10):
                raise RuntimeError("Timed out waiting for the second recording")
            return {"overview": rows[0]["text"]}

        def conflict(path, body):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self._req(path, body)
            self.assertEqual(err.exception.code, 409)

        rows = [{"speaker": "A", "text": "First meeting", "start": 0, "end": 1}]
        with patch.object(server.LiveSession, "start", fake_start), \
                patch.object(server.LiveSession, "_post_process", process_and_signal), \
                patch.object(transcribe, "process_session", return_value={"utterances": rows}), \
                patch.object(common, "LLMClient", return_value=Mock(enabled=True)), \
                patch.object(insights, "structured_summary", side_effect=wait_for_notes):
            first = self._json("/api/session/start", {"title": "A"})["state"]["id"]
            conflict("/api/session/new", {})
            self._json("/api/session/stop", {"session_id": first})
            try:
                self.assertTrue(generating.wait(3))
                conflict("/api/session/stop", {"session_id": first})
                self._json("/api/session/new", {"session_id": first})
                self.assertIsNone(self._json("/api/state")["state"])
                second = self._json("/api/session/start", {"title": "B"})["state"]["id"]
                self.assertNotEqual(first, second)
                self.assertIn(first, self._json("/api/state")["processing"])
                history = {s["id"]: s for s in self._json("/api/sessions")["sessions"]}
                self.assertTrue(history[first]["processing"])
                self.assertFalse(history[second]["processing"])
                self.assertTrue(self._json("/api/sessions/" + first)["session"]["job"]["running"])
                conflict("/api/sessions/" + first + "/delete", {})
                conflict("/api/session/stop", {"session_id": first})
                with self.assertRaises(ValueError):
                    server.start_job(first, lambda _: None)
            finally:
                finish.set()
                self.assertTrue(saved.wait(3))
            state = self._json("/api/state")
            self.assertNotIn(first, state["processing"])
            self.assertTrue(state["state"]["recording"])
            self.assertEqual(state["state"]["id"], second)
            self.assertIsNone(self._json("/api/sessions/" + second)["session"]["summary"])
            detail = self._json("/api/sessions/" + first)["session"]
            self.assertTrue(detail["job"]["done"])
            self.assertTrue(detail["job"]["notes_generated"])
            self.assertEqual(detail["summary"]["overview"], "First meeting")

    def test_upload_document_read_back_and_retry(self):
        def upload(name, data, mime="application/octet-stream"):
            url = self.base + "/api/wiki/materials/upload?" + urllib.parse.urlencode({"filename": name})
            req = urllib.request.Request(url, data=data, headers={"Content-Type": mime})
            with urllib.request.urlopen(req, timeout=5) as response:
                return json.load(response)["id"]

        content = "# 提问方法\n\n先核对发言中的假设。"
        file_id = upload("方法.md", content.encode("utf-8-sig"))
        self.assertEqual(file_id, upload("方法.md", content.encode()))
        other = upload("记录.txt", "另一份资料".encode())
        self.assertEqual({m["id"] for m in self._json("/api/wiki/materials")["materials"]}, {file_id, other})
        doc = self._json("/api/wiki/material?id=" + file_id)["material"]
        self.assertEqual((doc["title"], doc["body"]), ("方法.md", content))
        for name, data, mime, status in (
            ("x.pdf", b"sample", "application/octet-stream", 400),
            ("x.md", bytes([255]), "application/octet-stream", 400),
            ("x.txt", b"", "application/octet-stream", 400),
            ("x.txt", b"sample", "text/plain", 415),
            ("../x.md", b"sample", "application/octet-stream", 400),
        ):
            with self.subTest(name=name, status=status), self.assertRaises(urllib.error.HTTPError) as err:
                upload(name, data, mime)
            self.assertEqual(err.exception.code, status)

    def test_realtime_backend_is_independent_and_persisted(self):
        self.assertEqual(self._json("/api/settings")["settings"]["realtime"]["backend"], "qwen3-asr-0.6b")
        for backend in ("sensevoice", "whisper", "qwen3-asr-0.6b"):
            reply = self._json("/api/settings", {"settings": {"realtime": {"backend": backend}}})
            self.assertEqual(reply["settings"]["asr"]["backend"], "sensevoice")
            self.assertEqual(self._json("/api/settings")["settings"]["realtime"]["backend"], backend)
            with open(self.cfg_path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["realtime"]["backend"], backend)

    def test_import_session_speaker_attachments_export_kb_and_trash(self):
        wav_b64 = base64.b64encode(_make_wav_bytes()).decode("ascii")
        imp = self._json("/api/sessions/import", {
            "title": "架构评审会",
            "filename": "review.wav",
            "content_base64": wav_b64,
            "process": False,
        })
        self.assertTrue(imp["ok"])
        sid = imp["session"]["id"]
        sdir = os.path.join(self.rec_dir, sid)

        # 写入模拟转写，测试说话人改名/合并、知识库检索、编辑纪要与导出
        with open(os.path.join(sdir, "transcript.json"), "w", encoding="utf-8") as f:
            json.dump({
                "meta": {"title": "架构评审会", "started_at": "2026-12-10 22:00:00", "duration": 12.0},
                "utterances": [
                    {"start": 0.0, "end": 4.0, "speaker": "远端A", "text": "我们先看数字化平台方案", "track": "sys"},
                    {"start": 4.5, "end": 9.0, "speaker": "远端B", "text": "同意，周五前完成接口评审", "track": "sys"},
                ],
            }, f, ensure_ascii=False)

        # 重命名与合并说话人
        rn = self._json(f"/api/sessions/{sid}/speaker/rename", {"label": "远端A", "name": "王总"})
        self.assertEqual(rn["session"]["utterances"][0]["speaker"], "王总")
        with open(os.path.join(sdir, "transcript.md"), "r", encoding="utf-8") as f:
            self.assertIn("**王总**", f.read())

        mg = self._json(f"/api/sessions/{sid}/speaker/merge", {"src": "远端B", "dst": "王总"})
        self.assertEqual(mg["session"]["speaker_count"], 1)

        # 编辑纪要 & 多格式导出（含 slides HTML）
        ed = self._json(f"/api/sessions/{sid}/summary/edit", {
            "summary": {
                "overview": "确认数字化平台架构方案",
                "topics": [{"title": "平台架构", "detail": "采用本地离线识别"}],
                "actions": [{"task": "完成接口评审", "owner": "王总", "due": "周五", "status": "进行中"}],
                "decisions": ["确定方案"],
                "risks": ["排期紧张"],
                "participants": [],
            }
        })
        self.assertEqual(ed["session"]["summary"]["overview"], "确认数字化平台架构方案")

        for fmt in ("md", "txt", "json", "slides"):
            status, hdrs, raw = self._req(f"/api/sessions/{sid}/export?format={fmt}")
            self.assertEqual(status, 200)
            self.assertIn("filename*=UTF-8''", hdrs.get("Content-Disposition", ""))
            self.assertGreater(len(raw), 10)

        # 附件上传、下载与删除
        att_b64 = base64.b64encode(b"hello attachment").decode("ascii")
        up = self._json(f"/api/sessions/{sid}/attachments", {"name": "notes.txt", "content_base64": att_b64})
        self.assertEqual(len(up["session"]["attachments"]), 1)
        st_att, _h, raw_att = self._req(up["session"]["attachments"][0]["url"])
        self.assertEqual(st_att, 200)
        self.assertEqual(raw_att, b"hello attachment")
        rm = self._json(f"/api/sessions/{sid}/attachments/delete", {"name": "notes.txt"})
        self.assertEqual(len(rm["session"]["attachments"]), 0)

        # 跨会议检索
        kb = self._json("/api/kb/search", {"q": "数字化平台"})
        self.assertEqual(len(kb["hits"]), 1)
        self.assertEqual(kb["hits"][0]["speaker"], "王总")

        # 删除进回收站 → 恢复 → 再删 → 彻底删除
        self._json(f"/api/sessions/{sid}/delete", {})
        tr = self._json("/api/trash")
        self.assertEqual(len(tr["items"]), 1)
        tid = tr["items"][0]["id"]

        rst = self._json(f"/api/trash/{tid}/restore", {})
        self.assertTrue(rst["ok"])
        self.assertEqual(len(self._json("/api/sessions")["sessions"]), 1)

        self._json(f"/api/sessions/{rst['id']}/delete", {})
        tid2 = self._json("/api/trash")["items"][0]["id"]
        self._json(f"/api/trash/{tid2}/purge", {})
        self.assertEqual(len(self._json("/api/trash")["items"]), 0)

    def test_path_traversal_and_not_found(self):
        for bad in ("/api/sessions/nonexistent_id", "/media/../../README.md", "/../README.md"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(bad)
            self.assertIn(ctx.exception.code, (400, 404))


if __name__ == "__main__":
    unittest.main()
