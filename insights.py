# -*- coding: utf-8 -*-
"""LLM 侧的结构化能力：会议纪要（JSON）、实时要点、汇报邮件、会议问答。

界面需要结构化数据（卡片、表格、标签页），所以这里让模型直接吐 JSON，
再用容错解析拿回来；解析失败就退化成纯文本，前端照样能显示。
"""
from __future__ import annotations

import json
import re
import time

from common import LLMClient, fmt_ts, get_logger

LOG = get_logger("insights")


# ------------------------------------------------------------------ 工具

def transcript_text(utts: list[dict], limit_chars: int | None = None) -> str:
    lines = []
    size = 0
    for u in utts:
        line = f"[{fmt_ts(u.get('start', u.get('t', 0)))}] {u.get('speaker', '?')}：{u.get('text', '')}"
        if limit_chars and size + len(line) > limit_chars:
            lines.append("……（后文略）")
            break
        lines.append(line)
        size += len(line) + 1
    return "\n".join(lines)


def _close_unbalanced(s: str) -> str:
    """模型偶尔少写一个右括号，这里按栈把缺的补上（只补结构字符，不动内容）。"""
    stack: list[str] = []
    in_str = False
    esc = False
    for ch in s:
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            want = "{" if ch == "}" else "["
            if want in stack:
                while stack:
                    top = stack.pop()
                    if top == want:
                        break
            # 对不上的右括号直接忽略：只用来补"结尾被截断"这种最常见的情况，
            # 真正的畸形 JSON 交给"让模型自己修"那一层处理
    out = s.rstrip()
    if in_str:
        out += '"'
    for ch in reversed(stack):
        out += "}" if ch == "{" else "]"
    return out


def extract_json(text: str) -> dict | None:
    """从模型回复里抠出 JSON 对象（模型常带 ```json 围栏或前后废话）。"""
    if not text:
        return None
    s = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", s, re.S)
    if fence:
        s = fence.group(1).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start < 0:
        return None
    body = s[start:end + 1] if end > start else s[start:]
    cands = [body, body.replace("\n", " ")]
    # 少括号 / 尾逗号 / 中文引号
    cands.append(_close_unbalanced(body))
    cands.append(re.sub(r",\s*([}\]])", r"\1", body))
    cands.append(_close_unbalanced(re.sub(r",\s*([}\]])", r"\1", body)))
    for cand in cands:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def _as_list(v, key: str | None = None) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, dict):
        return [v]
    if isinstance(v, str):
        return [v] if v.strip() else []
    return []


def _str(x) -> str:
    if x is None:
        return ""
    if isinstance(x, str):
        return x.strip()
    if isinstance(x, (int, float)):
        return str(x)
    return json.dumps(x, ensure_ascii=False)


# ------------------------------------------------------------------ 会议纪要

DETAIL_HINT = {
    "concise": "只保留最关键的信息，每个条目一句话，条目数量尽量少。",
    "standard": "信息量适中，条目清晰，覆盖主要讨论点。",
    "detailed": "尽量完整，保留人名、数字、时间和分歧细节，条目可以较多。",
}

LANG_HINT = {
    "auto": "输出语言跟随转写语言（中文会议就输出中文）。",
    "zh": "一律用简体中文输出。",
    "en": "Write the whole summary in English.",
}

SUMMARY_JSON_PROMPT = """你是一位专业的会议纪要助理。下面是一场会议的逐字稿，每行格式为 [时间] 发言人：内容。

请只输出一个 JSON 对象（不要任何解释、不要 Markdown 围栏），结构如下：

{{
  "overview": "2~4 句话的会议概述：主题、参与情况、整体结论",
  "topics": [{{"title": "议题名", "detail": "这个议题讨论了什么、结论是什么"}}],
  "actions": [{{"task": "待办事项", "owner": "负责人（没有就填—）", "due": "截止时间（没有就填—）", "status": "未开始|进行中|已完成"}}],
  "decisions": ["明确达成的决议"],
  "risks": ["未决问题、风险或依赖"],
  "participants": [{{"name": "发言人", "role": "主持人|参会人", "points": ["他的主要观点或贡献"]}}]
}}

要求：
- 忠实于原文，不编造；没有内容的数组就填空数组 []；
- {detail}
- {lang}
{custom}"""


def _md_section(md: str, *names: str) -> str:
    """从 Markdown 里取某个小节的内容。"""
    lines = (md or "").splitlines()
    out, grab = [], False
    for line in lines:
        if line.startswith("#"):
            head = line.lstrip("#").strip()
            grab = any(n in head for n in names)
            if grab:
                continue
        if grab:
            out.append(line)
    return "\n".join(out).strip()


def markdown_to_struct(md: str) -> dict:
    """Markdown 纪要 → 界面用的结构化 dict（JSON 解析失败时的兜底）。"""
    def bullets(text: str) -> list[str]:
        res = []
        for l in (text or "").splitlines():
            l = l.strip()
            if not l or l.startswith("|") or l.startswith("---"):
                continue
            l = re.sub(r"^[-*•]\s*", "", l)
            if l:
                res.append(l)
        return res

    overview = _md_section(md, "会议概览", "概述", "概览")
    topics = []
    for b in bullets(_md_section(md, "议题", "讨论要点")):
        m = re.match(r"^(.{2,20}?)\s*[:：]\s*(.+)$", b)
        if m:
            topics.append({"title": m.group(1).strip(), "detail": m.group(2).strip()})
        else:
            topics.append({"title": b[:18], "detail": b})
    actions = []
    header_words = ("事项", "负责人", "期限", "截止", "状态", "行动项", "待办")
    for line in _md_section(md, "待办").splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2 or all(set(c) <= set("-: ") for c in cells):
            continue
        if all(any(w in c for w in header_words) for c in cells):
            continue          # 表头行
        actions.append({"task": cells[0], "owner": cells[1] if len(cells) > 1 else "—",
                        "due": cells[2] if len(cells) > 2 else "—",
                        "status": cells[3] if len(cells) > 3 else "未开始"})
    participants = []
    for b in bullets(_md_section(md, "发言人观点", "各发言人")):
        m = re.match(r"^(.{1,20}?)\s*[:：]\s*(.+)$", b)
        if m:
            participants.append({"name": m.group(1).strip(), "role": "参会人",
                                 "points": [x.strip() for x in re.split(r"[；;]", m.group(2)) if x.strip()]})
    return {
        "overview": overview or "（无）",
        "topics": topics,
        "actions": actions,
        "decisions": bullets(_md_section(md, "决议", "结论")),
        "risks": bullets(_md_section(md, "未决", "风险", "问题")),
        "participants": participants,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "format": "markdown",
    }


def structured_summary(client: LLMClient, utts: list[dict], *, detail: str = "standard",
                       language: str = "auto", custom_prompt: str = "",
                       progress=None) -> dict:
    """返回结构化纪要 dict；失败抛异常。"""
    if not client.enabled:
        raise RuntimeError("LLM 未配置（设置 → AI 模型设置）")

    def say(m):
        if progress:
            progress(m)

    prompt = SUMMARY_JSON_PROMPT.format(
        detail=DETAIL_HINT.get(detail, DETAIL_HINT["standard"]),
        lang=LANG_HINT.get(language, LANG_HINT["auto"]),
        custom=(f"- 额外要求：{custom_prompt.strip()}" if custom_prompt.strip() else ""),
    )
    text = transcript_text(utts)

    if len(text) <= client.max_input_chars:
        say("正在生成会议纪要…")
        raw = client.chat([{"role": "system", "content": prompt},
                           {"role": "user", "content": text}], max_tokens=4000)
    else:
        # 太长：先分段摘要，再合并成结构化纪要
        say("文字稿较长，分段摘要后合并…")
        from transcribe import _chunks
        parts = _chunks(utts, client.max_input_chars,
                        lambda u: f"[{fmt_ts(u.get('start', u.get('t', 0)))}] {u.get('speaker', '?')}：{u.get('text', '')}")
        partials = []
        for i, part in enumerate(parts, 1):
            say(f"分段摘要 {i}/{len(parts)}…")
            chunk = "\n".join(
                f"[{fmt_ts(u.get('start', u.get('t', 0)))}] {u.get('speaker', '?')}：{u.get('text', '')}"
                for u in part)
            partials.append(client.chat([
                {"role": "system", "content": "你是会议纪要助理。请对这段会议片段做要点摘要，保留人名、数字、决议和待办，用中文。"},
                {"role": "user", "content": f"片段 {i}/{len(parts)}：\n{chunk}"},
            ], max_tokens=1500))
        merged = "\n\n".join(f"### 片段 {i}\n{p}" for i, p in enumerate(partials, 1))
        say("正在合并成完整纪要…")
        raw = client.chat([{"role": "system", "content": prompt},
                           {"role": "user", "content": f"以下是同一场会议各片段的摘要，请合并成一份完整纪要：\n\n{merged}"}],
                          max_tokens=4000)

    obj = extract_json(raw)
    if obj is None:
        # 让模型自己修 JSON 语法
        LOG.warning("纪要 JSON 解析失败，尝试让模型修复")
        try:
            say("纪要格式有误，正在自动修正…")
            fixed = client.chat([
                {"role": "user", "content": (
                    "下面是上一次输出，JSON 语法有问题（可能少了括号或引号）。\n"
                    "请只修正语法错误，内容不要改写，不要增删条目，"
                    "只输出一个合法的 JSON 对象，不要任何解释。\n\n" + raw)},
            ], max_tokens=4000)
            obj = extract_json(fixed)
        except Exception as e:
            LOG.warning("修复失败：%s", e)

    if obj is None:
        # 兜底：退回 Markdown 纪要，再解析成结构化
        LOG.warning("JSON 仍解析不了，改用 Markdown 纪要兜底")
        try:
            from transcribe import summarize
            say("正在用备用格式生成纪要…")
            md = summarize(client, utts)
            struct = markdown_to_struct(md)
            struct["raw_text"] = md
            return struct
        except Exception as e:
            LOG.warning("Markdown 兜底也失败：%s", e)
            return {"overview": raw.strip(), "topics": [], "actions": [], "decisions": [],
                    "risks": [], "participants": [], "raw_text": raw.strip()}

    out = {
        "overview": _str(obj.get("overview")),
        "topics": [{"title": _str(t.get("title")) if isinstance(t, dict) else _str(t),
                    "detail": _str(t.get("detail")) if isinstance(t, dict) else ""}
                   for t in _as_list(obj.get("topics"))],
        "actions": [{"task": _str(a.get("task")), "owner": _str(a.get("owner")) or "—",
                     "due": _str(a.get("due")) or "—",
                     "status": _str(a.get("status")) or "未开始"}
                    for a in _as_list(obj.get("actions")) if isinstance(a, dict)],
        "decisions": [_str(x) for x in _as_list(obj.get("decisions")) if _str(x)],
        "risks": [_str(x) for x in _as_list(obj.get("risks")) if _str(x)],
        "participants": [{"name": _str(p.get("name")), "role": _str(p.get("role")) or "参会人",
                          "points": [_str(x) for x in _as_list(p.get("points")) if _str(x)]}
                         for p in _as_list(obj.get("participants")) if isinstance(p, dict)],
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return out


def struct_to_markdown(s: dict, meta: dict | None = None) -> str:
    meta = meta or {}
    lines = ["# 会议纪要", ""]
    if meta.get("title"):
        lines += [f"**{meta['title']}**", ""]
    if meta.get("started_at"):
        lines += [f"- 时间：{meta['started_at']}",
                  f"- 时长：{fmt_ts(meta.get('duration', 0))}", ""]
    if s.get("overview"):
        lines += ["## 会议概览", "", s["overview"], ""]
    if s.get("topics"):
        lines += ["## 关键议题", ""]
        for i, t in enumerate(s["topics"], 1):
            lines.append(f"{i}. **{t['title']}**：{t['detail']}")
        lines.append("")
    if s.get("actions"):
        lines += ["## 行动项", "", "| 行动项 | 负责人 | 截止时间 | 状态 |", "| --- | --- | --- | --- |"]
        for a in s["actions"]:
            lines.append(f"| {a['task']} | {a['owner']} | {a['due']} | {a['status']} |")
        lines.append("")
    if s.get("decisions"):
        lines += ["## 会议决议", ""] + [f"- {d}" for d in s["decisions"]] + [""]
    if s.get("risks"):
        lines += ["## 风险 / 问题", ""] + [f"- {r}" for r in s["risks"]] + [""]
    if s.get("participants"):
        lines += ["## 参会人观点", ""]
        for p in s["participants"]:
            lines.append(f"### {p['name']}（{p['role']}）")
            lines += [f"- {x}" for x in p["points"]] or ["- （无）"]
            lines.append("")
    if s.get("raw_text"):
        lines += [s["raw_text"], ""]
    return "\n".join(lines).strip() + "\n"


# ------------------------------------------------------------------ 实时要点

LIVE_PROMPT = """你是会议实时助手。下面是会议进行到目前为止的转写内容（每行 [时间] 发言人：内容）。

请只输出一个 JSON 对象：
{{
  "points": ["已经出现的关键要点，每条一句话"],
  "actions": [{{"task": "待办", "owner": "负责人或—", "due": "期限或—"}}],
  "issues": ["提出的问题、风险或待确认事项"]
}}

要求：
- 只写原文里真实出现过的内容，不要推测；
- 每类最多 {limit} 条，写最重要的；
- 用中文，不要输出解释。"""


def live_insights(client: LLMClient, utts: list[dict], limit: int = 6) -> dict:
    if not client.enabled or not utts:
        return {"points": [], "actions": [], "issues": []}
    text = transcript_text(utts[-120:], limit_chars=client.max_input_chars)
    try:
        raw = client.chat([{"role": "system", "content": LIVE_PROMPT.format(limit=limit)},
                           {"role": "user", "content": text}], max_tokens=1200, retries=2)
    except Exception as e:
        LOG.warning("实时要点提取失败：%s", e)
        return {"points": [], "actions": [], "issues": []}
    obj = extract_json(raw)
    if not obj:
        return {"points": [], "actions": [], "issues": []}
    return {
        "points": [_str(x) for x in _as_list(obj.get("points")) if _str(x)][:limit],
        "actions": [{"task": _str(a.get("task")), "owner": _str(a.get("owner")) or "—",
                     "due": _str(a.get("due")) or "—"}
                    for a in _as_list(obj.get("actions")) if isinstance(a, dict)][:limit],
        "issues": [_str(x) for x in _as_list(obj.get("issues")) if _str(x)][:limit],
    }


# ------------------------------------------------------------------ 邮件 / 问答

def summary_email(client: LLMClient, struct: dict, meta: dict) -> str:
    if not client.enabled:
        raise RuntimeError("LLM 未配置")
    prompt = (
        "你是会议助理。请根据下面的会议纪要 JSON 写一封会后汇报邮件正文。\n"
        "要求：开头一句结论先行，然后列出关键进展、待办（含负责人和期限）、需要关注的风险；\n"
        "语气专业简洁，不要写主题行和落款之外的客套话；用中文；纯文本，不要 Markdown 标记。"
    )
    return client.chat([{"role": "system", "content": prompt},
                        {"role": "user", "content": json.dumps(struct, ensure_ascii=False)}],
                       max_tokens=1500)


def ask(client: LLMClient, question: str, context: str, history: list[dict] | None = None) -> str:
    if not client.enabled:
        raise RuntimeError("LLM 未配置")
    msgs = [{
        "role": "system",
        "content": ("你是会议助手。下面是会议转写/纪要资料，请基于它回答问题。\n"
                    "规则：只依据资料回答，资料里没有就直说没有；引用时带上发言人；用中文，简洁。"),
    }]
    for h in (history or [])[-6:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            msgs.append({"role": h["role"], "content": h["content"]})
    msgs.append({"role": "user", "content": f"资料：\n{context}\n\n问题：{question}"})
    return client.chat(msgs, max_tokens=2000)
