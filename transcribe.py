# -*- coding: utf-8 -*-
"""会后精修：语音识别 → 说话人分离 → 热词纠错 → 会议总结。

输入是 voice_record.py 产生的会话目录（含 sys.wav / mic.wav / session.json），
也可以直接给一个 wav 文件（单轨模式，说话人由声纹聚类区分）。

输出（都写在会话目录里）：
    transcript.json   结构化文字稿（含时间戳、说话人、原始文本）
    transcript.md     可直接阅读的文字稿
    summary.md        会议总结（需要 config.json 里配好 LLM）
    mixed.wav         可选，--mix 生成，供人耳试听

用法：
    python transcribe.py <会话目录>
    python transcribe.py <会话目录> --mix --num-speakers 3
    python transcribe.py some.wav --no-summary
"""
from __future__ import annotations

import argparse
import hashlib
import multiprocessing
from pathlib import Path
import wave
from meeting_wiki import atomic
import json
import os
import re
import sys
import time

import numpy as np
import voice_profiles as voices

from common import (LLMClient, build_prompt, fmt_ts, get_logger, hotword_list,
                    load_config, resolve_path, resample, write_wav_float)
from asr_engine import create_engine

LOG = get_logger("transcribe")


# ------------------------------------------------------------------ 识别

def read_track(path):
    # Resample in small windows instead of loading hours of full-rate PCM twice.
    with wave.open(path, "rb") as source:
        if source.getsampwidth() != 2:
            raise ValueError("Only 16-bit WAV audio is supported")
        rate = source.getframerate()
        channels = source.getnchannels()
        samples = np.empty((source.getnframes()*16000 + rate-1)//rate, np.float32)
        offset = 0
        while raw := source.readframes(rate*30):
            block = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
            if channels > 1:
                block = block.reshape(-1, channels).mean(axis=1)
            data = resample(block, rate, 16000)
            samples[offset:offset+len(data)] = data
            offset += len(data)
        if offset != len(samples):
            raise ValueError("Incomplete WAV file")
        return samples


def transcribe_windows(engine, audio, cache, say, cuts=()):
    size = 300 * 16000
    segments = []
    for pos in range(0, len(audio), size):
        chunk = audio[pos:pos+size]
        path = cache / f"{pos}.json"
        if len(audio) > size:
            say(f"Transcribing minutes {pos//960000}–{(pos+len(chunk)+959999)//960000}…")
        if path.is_file():
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = []
            end = pos + len(chunk)
            start = pos
            for stop in [c for c in cuts if pos < c < end] + [end]:
                part = run_asr(engine, audio[start:stop])
                if start != pos:  # Qwen has segment times only.
                    for row in part:
                        row["start"] += (start - pos) / 16000
                        row["end"] += (start - pos) / 16000
                rows.extend(part)
                start = stop
            if len(audio) > size and rows:
                atomic(path, json.dumps(rows, ensure_ascii=False))
        for row in rows:
            for field in ("start", "end"):
                row[field] += pos/16000
            for word in row.get("words") or []:
                word["s"] += pos/16000
                word["e"] += pos/16000
            segments.append(row)
    return segments


def run_asr(engine, audio16: np.ndarray) -> list[dict]:
    t0 = time.time()
    segs = engine.transcribe(audio16)
    LOG.info("识别完成（%s）：%d 段，用时 %.1fs", engine.name, len(segs), time.time() - t0)
    return segs


# ------------------------------------------------------------------ 说话人分离

def diarize(path: str, cfg: dict, num_speakers: int, progress=None) -> list[tuple[float, float, int]]:
    # sherpa's native call can hold the GIL for an entire track. Spawn on both
    # platforms so the HTTP server and the next recording can keep running.
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    worker = ctx.Process(target=_diarize_worker, daemon=True,
                         args=(path, cfg.get("diarization", {}), num_speakers, send))
    with receive, send:
        worker.start()
        send.close()
        try:
            while True:
                kind, value = receive.recv()
                if kind == "result":
                    return value
                if kind == "error":
                    raise RuntimeError(f"Speaker identification failed: {value}")
                if progress:
                    progress(value)
        except EOFError:
            raise RuntimeError("Speaker identification stopped unexpectedly.") from None
        finally:
            worker.join(timeout=2)
            if worker.is_alive():
                worker.terminate()
                worker.join()
            worker.close()


def _diarize_worker(path, settings, speakers, out):
    # The WAV stays on disk. Never pickle hours of samples or the AI configuration.
    last = -1

    def report(done, total):
        nonlocal last
        if total and done * 100 // total > last:
            last = done * 100 // total
            out.send(("progress", (done, total)))
        return 0

    with out:
        try:
            segments = _identify_speakers(read_track(path), settings, speakers, report)
            out.send(("result", segments))
        except Exception as exc:
            out.send(("error", str(exc)))


def _identify_speakers(audio16, d, num_speakers, report):
    if d.get("community"):
        import torch
        from pyannote.audio import Pipeline
        pipeline = Pipeline.from_pretrained(resolve_path("models/community-1"))
        options = {"num_speakers": num_speakers} if num_speakers > 0 else {}
        output = pipeline({"waveform": torch.from_numpy(audio16.copy()).unsqueeze(0),
                           "sample_rate": 16000}, **options)
        labels = {}
        return [(turn.start, turn.end, labels.setdefault(name, len(labels)))
                for turn, _, name in output.exclusive_speaker_diarization.itertracks(yield_label=True)]
    seg_model = resolve_path(d["segmentation_model"])
    emb_model = resolve_path(d["embedding_model"])
    if not (os.path.exists(seg_model) and os.path.exists(emb_model)):
        LOG.warning("说话人模型缺失（先跑 python setup_models.py），该轨按单说话人处理")
        return []

    import sherpa_onnx
    threads = int(d.get("num_threads", 4))
    segmentation = sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=seg_model)
    if hasattr(segmentation, "window_shift_ratio"):
        # Keep 75% overlap and cluster the whole track together.
        segmentation.window_shift_ratio = 0.25
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=segmentation,
            num_threads=threads, provider="cpu",
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=emb_model, num_threads=threads, provider="cpu"),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=num_speakers, threshold=float(d.get("threshold", 0.5))),
        min_duration_on=float(d.get("min_duration_on", 0.3)),
        min_duration_off=float(d.get("min_duration_off", 0.5)),
    )
    sd = sherpa_onnx.OfflineSpeakerDiarization(config)
    need_sr = int(getattr(sd, "sample_rate", 16000) or 16000)
    if need_sr != 16000:
        LOG.warning("分离模型要求 %d Hz，音频按 %d Hz 处理", need_sr, 16000)
    t0 = time.time()
    if hasattr(segmentation, "window_shift_ratio"):
        result = sd.process(audio16, callback=report)
    else:
        result = sd.process(audio16)
    segs = [(float(s.start), float(s.end), int(s.speaker)) for s in result.sort_by_start_time()]
    LOG.info("说话人分离：%d 段 / %d 人，用时 %.1fs", len(segs), result.num_speakers, time.time() - t0)
    return segs


def speaker_at(diar: list[tuple[float, float, int]], t: float, default: int = -1) -> int:
    """t 时刻属于哪个说话人；落在空隙里就找最近的一段（0.5s 内）。"""
    for s, e, spk in diar:
        if s <= t <= e:
            return spk
    best, best_gap = default, 0.5
    for s, e, spk in diar:
        gap = min(abs(t - s), abs(t - e))
        if gap < best_gap:
            best, best_gap = spk, gap
    return best


PUNCT = set(" \t\n,，。.!！?？:：;；、\"'“”‘’()（）[]【】—-…·~")


def _is_punct(token: str) -> bool:
    t = (token or "").strip()
    return not t or all(ch in PUNCT for ch in t)


def build_utterances(segments: list[dict], diar: list[tuple[float, float, int]],
                     label_map: dict[int, str], default_label: str,
                     pauses: list[dict] | None = None) -> list[dict]:
    """把识别结果按说话人切分成一句一句（词/字级时间戳对齐）。

    细节：标点跟随上一位说话人；落在分离空隙里的字沿用上一位说话人，
    避免产出"远端?：。"这种碎片。
    """
    def in_pause(t: float) -> bool:
        return any(p["start_seconds"] <= t <= p["end_seconds"] for p in (pauses or []))

    def make(words: list[dict], spk: str) -> dict | None:
        text = "".join(w["w"] for w in words).strip()
        if not text or all(ch in PUNCT for ch in text):
            return None
        return {
            "start": round(words[0]["s"], 2),
            "end": round(words[-1]["e"], 2),
            "speaker": spk,
            "text": text,
        }

    utts: list[dict] = []
    last_spk: str | None = None
    for seg in segments:
        words = seg["words"] or [{"s": seg["start"], "e": seg["end"], "w": seg["text"]}]
        cur_spk: str | None = None
        cur_words: list[dict] = []

        for w in words:
            mid = (w["s"] + w["e"]) / 2
            if in_pause(mid):
                continue
            if cur_spk is not None and _is_punct(w["w"]):
                cur_words.append(w)          # 标点不单独成句
                continue
            idx = speaker_at(diar, mid) if diar else -1
            spk = label_map.get(idx) if idx >= 0 else None
            if spk is None:
                spk = last_spk or default_label
            if spk != cur_spk:
                if cur_words:
                    u = make(cur_words, cur_spk)
                    if u:
                        utts.append(u)
                cur_spk, cur_words = spk, []
            cur_words.append(w)
            last_spk = spk

        if cur_words:
            u = make(cur_words, cur_spk)
            if u:
                utts.append(u)
    return utts


# ------------------------------------------------------------------ 混音（可选）

def make_mixed(sys_audio, sys_sr, mic_audio, mic_sr, out_path):
    """两轨按墙上时钟已对齐，短的一路末尾补静音；各自归一化后相加并软限幅。"""
    sr = sys_sr
    mic = resample(mic_audio, mic_sr, sr) if mic_sr != sr else mic_audio
    n = max(len(sys_audio), len(mic))
    a = np.zeros(n, dtype=np.float32)
    b = np.zeros(n, dtype=np.float32)
    a[:len(sys_audio)] = sys_audio
    b[:len(mic)] = mic

    def norm(x, target):
        peak = float(np.max(np.abs(x))) if len(x) else 0.0
        return x * (target / peak) if peak > 1e-4 else x

    mixed = norm(a, 0.7) + norm(b, 0.85)
    mixed = np.tanh(mixed * 1.1) / np.tanh(1.1)     # 软限幅，避免硬削波
    write_wav_float(out_path, mixed, sr)
    LOG.info("已生成试听混音：%s", out_path)


# ------------------------------------------------------------------ 输出

def write_transcript_md(path: str, utts: list[dict], meta: dict) -> None:
    speakers = []
    for u in utts:
        if u["speaker"] not in speakers:
            speakers.append(u["speaker"])
    lines = ["# 会议文字稿", "",
             f"- 时间：{meta.get('started_at', '—')}",
             f"- 时长：{fmt_ts(meta.get('duration', 0))}",
             f"- 发言人：{'、'.join(speakers) if speakers else '—'}",
             f"- 发言条数：{len(utts)}", ""]
    for u in utts:
        lines.append(f"[{fmt_ts(u['start'])}] **{u['speaker']}**：{u['text']}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def transcript_text(utts: list[dict]) -> str:
    return "\n".join(f"[{fmt_ts(u['start'])}] {u['speaker']}：{u['text']}" for u in utts)


# ------------------------------------------------------------------ LLM

def _chunks(items: list, limit: int, render) -> list[list]:
    out, cur, size = [], [], 0
    for it in items:
        s = len(render(it))
        if cur and size + s > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += s + 1
    if cur:
        out.append(cur)
    return out


def correct_terms(client: LLMClient, utts: list[dict], hotwords: list[str]) -> int:
    """按热词表纠正同音错字。只替换术语，不改语义和格式。"""
    if not hotwords or not client.enabled:
        return 0
    changed = 0
    batches = _chunks(utts, client.max_input_chars, lambda u: u["text"])
    for bi, batch in enumerate(batches, 1):
        numbered = "\n".join(f"{i}\t{u['text']}" for i, u in enumerate(batch))
        prompt = (
            "你是语音转写校对员。下面是会议录音的识别文本（每行：序号<TAB>文本）。\n"
            "请只修正其中与下列专有名词/行业黑话相关的同音错字、错别字和断词错误。\n"
            f"专有名词表：{'、'.join(hotwords)}\n"
            "规则：\n"
            "1. 表中的词如果被识别成了发音相近的其他字，必须改回表中的写法"
            "（例：表里有“开放时间”，文本写成“开饭时间”，就要改成“开放时间”）；\n"
            "2. 不要改写句子结构，不要增删内容；\n"
            "3. 表里没有的词、不确定的地方一律保持原样；\n"
            "4. 输出格式严格为：每行 序号<TAB>修正后的文本，行数与输入完全一致，不要输出任何解释。\n\n"
            f"输入：\n{numbered}"
        )
        try:
            reply = client.chat([{"role": "user", "content": prompt}],
                                max_tokens=max(800, len(numbered) // 2))
        except Exception as e:
            LOG.warning("术语纠错失败（第 %d 批）：%s", bi, e)
            continue
        fixed: dict[int, str] = {}
        for line in reply.splitlines():
            line = line.strip()
            if not line:
                continue
            m = re.match(r"^(\d+)\s*[\t.、:：]\s*(.*)$", line) or re.match(r"^(\d+)\s+(.*)$", line)
            if m:
                fixed[int(m.group(1))] = m.group(2).strip()
        for i, u in enumerate(batch):
            new = fixed.get(i)
            if new and new != u["text"] and abs(len(new) - len(u["text"])) <= max(6, len(u["text"]) // 2):
                u["text_raw"] = u.get("text_raw", u["text"])
                u["text"] = new
                changed += 1
    return changed


SUMMARY_PROMPT = """你是一位专业的会议纪要助理。下面是一场会议的逐字稿，每行格式为 [时间] 发言人：内容。
请输出一份 Markdown 格式的会议纪要，包含以下小节：

## 会议概览
一句话说明会议主题、参与人和整体结论。

## 议题与讨论要点
按议题分条列出讨论内容。

## 决议与结论
明确达成一致的事项。

## 待办事项
用表格：事项 | 负责人 | 期限。原文没有的信息填"—"。

## 各发言人观点
每个发言人的主要立场和贡献。

## 未决问题与风险
没有解决的分歧、待确认的信息。

要求：忠实于原文，不编造；没有内容的小节写"（无）"；用中文。"""


def summarize(client: LLMClient, utts: list[dict]) -> str:
    if not client.enabled:
        raise RuntimeError("No AI model configured")
    text = transcript_text(utts)
    if len(text) <= client.max_input_chars:
        return client.chat([
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": text},
        ], max_tokens=3000)

    LOG.info("文字稿较长（%d 字），分段摘要后再合并", len(text))
    parts = _chunks(utts, client.max_input_chars, lambda u: f"[{fmt_ts(u['start'])}] {u['speaker']}：{u['text']}")
    partials = []
    for i, part in enumerate(parts, 1):
        chunk_text = "\n".join(f"[{fmt_ts(u['start'])}] {u['speaker']}：{u['text']}" for u in part)
        partials.append(client.chat([
            {"role": "system", "content": "你是会议纪要助理。请对这段会议片段做要点摘要，保留人名、数字、决议和待办，用中文。"},
            {"role": "user", "content": f"片段 {i}/{len(parts)}：\n{chunk_text}"},
        ], max_tokens=1500))

    merged = "\n\n".join(f"### 片段 {i}\n{p}" for i, p in enumerate(partials, 1))
    return client.chat([
        {"role": "system", "content": SUMMARY_PROMPT},
        {"role": "user", "content": f"以下是同一场会议各片段的摘要，请合并成一份完整纪要：\n\n{merged}"},
    ], max_tokens=3000)


# ------------------------------------------------------------------ 主流程

def process_session(cfg: dict, target: str, *, backend: str | None = None,
                    model_override: str | None = None, extra_hotwords: list[str] | None = None,
                    num_speakers: int | None = None, do_summary: bool = True,
                    do_correct: bool = True, mix: bool = False,
                    only_track: str | None = None, progress=None) -> dict:
    """对一次会话做完整后处理：识别 → 分离 → 纠错 → 总结。

    CLI 和录音界面共用这一个函数，progress 是进度回调（给界面用）。
    返回结果字典：会话目录、文字稿路径、纪要路径、纪要正文等。
    """
    def say(msg: str) -> None:
        if progress is not None:
            progress(msg)
        LOG.info(msg)

    hotwords = hotword_list(cfg, extra_hotwords)
    prompt = build_prompt(cfg, extra_hotwords)
    spk_cfg = cfg.get("speakers", {})
    mic_label = spk_cfg.get("mic_label", "Me")
    remote_prefix = spk_cfg.get("remote_prefix", "Speaker ")
    if num_speakers is None:
        num_speakers = int(cfg.get("diarization", {}).get("num_speakers", -1))

    target = os.path.abspath(target)
    single_file = os.path.isfile(target)
    if single_file:
        session_dir = os.path.dirname(target)
        meta = {"started_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                            time.localtime(os.path.getmtime(target)))}
        tracks = {"single": target}
    else:
        session_dir = target
        with open(os.path.join(session_dir, "session.json"), "r", encoding="utf-8") as f:
            meta = json.load(f)
        tracks = {n: os.path.join(session_dir, t["file"]) for n, t in meta.get("tracks", {}).items()}
        if only_track:
            tracks = {k: v for k, v in tracks.items() if k == only_track}
        if not tracks:
            raise RuntimeError("No audio tracks to process in this meeting folder")

    engine = None
    all_utts: list[dict] = []
    caches = []
    loaded: dict[str, tuple[np.ndarray, int]] = {}

    for name, path in tracks.items():
        if not os.path.exists(path):
            LOG.warning("音轨不存在，跳过：%s", path)
            continue
        single_mic = name == "mic" and not cfg.get("diarization", {}).get("diarize_mic", False)
        if not single_mic:
            say(f"Identifying speakers on {name} track…")

            def report(counts):
                done, total = counts
                if progress:
                    progress(f"Identifying speakers on {name} track · {done}/{total} voice windows"
                             if done < total else f"Grouping speakers on {name} track…")

            diar = diarize(path, cfg, num_speakers, report)
        a16 = read_track(path)
        if mix or cfg.get("asr", {}).get("cloud_refine"):
            loaded[name] = (a16, 16000)
        if single_mic:
            diar, label_map, default_label = [], {}, mic_label
        else:
            # 按首次出现顺序命名：A/B/C…
            order: dict[int, str] = {}
            for _s, _e, spk in sorted(diar, key=lambda x: x[0]):
                if spk not in order:
                    order[spk] = voices.label("Mic " if name == "mic" else remote_prefix, len(order))
            if diar and (len(order) > 1 or cfg["diarization"].get("recognize_profiles")):
                say(f"Matching speakers on {name} track…")
                try:
                    voices.reconcile(cfg, a16, diar, order, allow_merge=num_speakers <= 0)
                except Exception as exc:
                    LOG.warning("Using original speaker clusters: %s", exc)
            label_map = order
            default_label = f"{remote_prefix}?" if diar else (remote_prefix.strip() or remote_prefix)

        if engine is None:
            say("Loading speech engine…")
            engine = create_engine(cfg, backend, model_override)
            if hasattr(engine, "set_prompt"):
                engine.set_prompt(prompt)

        # Qwen returns one timestamp per segment. Never combine successive
        # speakers into one input and assign all their words to its midpoint.
        cuts = []
        if engine.name.startswith("Qwen3-ASR"):
            turns = sorted(diar)
            cuts = sorted({round((end + start) * 8000)
                           for (_, end, prev), (start, _, cur) in zip(turns, turns[1:])
                           if end <= start and label_map[prev] != label_map[cur]})
        say(f"Transcribing {name} track ({len(a16) / 960000:.1f} min)…")
        source = [path, os.stat(path).st_mtime_ns, len(a16), str(engine.name), model_override,
                  cfg.get("asr"), hotwords, prompt, cuts]
        key = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        cache = Path(session_dir) / ".asr-parts" / key
        caches.append(cache)
        segs = transcribe_windows(engine, a16, cache, say, cuts)
        if not segs:
            LOG.warning("音轨 %s 没有识别出内容", name)
            continue

        if single_mic and cfg.get("diarization", {}).get("recognize_profiles"):
            # A personal microphone still needs name matching, without splitting it into speakers.
            turns = [(seg["start"], seg["end"], 0) for seg in segs]
            labels = {0: mic_label}
            try:
                voices.reconcile(cfg, a16, turns, labels, allow_merge=False)
                default_label = labels[0]
            except Exception as exc:
                LOG.warning("Using microphone label: %s", exc)
        pauses = (meta.get("tracks", {}).get(name, {}) or {}).get("pauses") if not single_file else None
        utts = build_utterances(segs, diar, label_map, default_label, pauses)
        for u in utts:
            u["track"] = name
        all_utts.extend(utts)

    if not all_utts:
        raise RuntimeError("No speech was detected")

    all_utts.sort(key=lambda u: u["start"])
    warning = ""
    if cfg.get("asr", {}).get("cloud_refine", False):
        from cloud_transcribe import api_key, refine_turns
        try:
            all_utts = refine_turns(all_utts, loaded, api_key(cfg), say)
        except RuntimeError as e:
            warning = f"GPT refinement didn't finish; using the local transcript. {e}"
            say(warning)
    meta["duration"] = max(u["end"] for u in all_utts)

    client = LLMClient(cfg)
    if do_correct and cfg.get("llm", {}).get("correct_terms", True) and hotwords:
        say("Correcting with hotword list…")
        n = correct_terms(client, all_utts, hotwords)
        say(f"Hotword correction: {n} fixes")

    # Explicit substitutions take precedence over optional AI correction.
    if cfg.get("replacements"):
        from common import replace_terms
        for u in all_utts:
            u["text"] = replace_terms(u["text"], cfg["replacements"])
    say("Writing transcript…")
    transcript_path = os.path.join(session_dir, "transcript.md")
    atomic(Path(session_dir) / "transcript.json", json.dumps(
        {"meta": meta, "hotwords": hotwords, "utterances": all_utts}, ensure_ascii=False, indent=2))
    write_transcript_md(transcript_path, all_utts, meta)
    import shutil
    for cache in caches:
        shutil.rmtree(cache, ignore_errors=True)

    if mix and "sys" in loaded and "mic" in loaded:
        say("Creating preview mix…")
        make_mixed(*loaded["sys"], *loaded["mic"], os.path.join(session_dir, "mixed.wav"))

    summary_text = ""
    summary_path = os.path.join(session_dir, "summary.md")
    summary_error = None
    if do_summary:
        if not client.enabled:
            summary_error = "No AI model configured; skipped notes (see the llm section of config.json)"
            LOG.warning("%s", summary_error)
        else:
            say("Generating meeting notes (AI model, usually 10–60 s)…")
            try:
                from insights import structured_summary, struct_to_markdown
                from meeting_notes import save_notes
                notes = structured_summary(client, all_utts, directory=session_dir, progress=say)
                save_notes(session_dir, notes, meta)
                summary_text = struct_to_markdown(notes, meta)
            except Exception as e:
                summary_error = f"Couldn't generate notes: {e}"
                LOG.error("%s", summary_error)

    return {
        "session_dir": session_dir,
        "meta": meta,
        "utterances": all_utts,
        "hotwords": hotwords,
        "transcript_path": transcript_path,
        "refine_warning": warning,
        "summary_path": summary_path if summary_text else "",
        "summary": summary_text,
        "summary_error": summary_error,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="会议录音 → 文字稿 + 说话人 + 总结")
    ap.add_argument("target", help="会话目录，或单个 wav 文件")
    ap.add_argument("--no-summary", action="store_true")
    ap.add_argument("--no-correct", action="store_true", help="跳过热词纠错")
    ap.add_argument("--mix", action="store_true", help="额外生成 mixed.wav 供试听")
    ap.add_argument("--num-speakers", type=int, default=None, help="远端说话人数量（默认自动）")
    ap.add_argument("--backend", default=None, help="识别引擎：sensevoice / paraformer / whisper")
    ap.add_argument("--model", default=None, help="覆盖 config 里的识别模型（仅 whisper）")
    ap.add_argument("--hotwords", default=None, help="逗号分隔的额外热词")
    ap.add_argument("--only-track", choices=["sys", "mic"], default=None)
    ap.add_argument("--quiet", action="store_true", help="不把文字稿和纪要打印到控制台")
    args = ap.parse_args()

    cfg = load_config()
    extra_hw = [w.strip() for w in (args.hotwords or "").split(",") if w.strip()]
    try:
        res = process_session(
            cfg, args.target,
            backend=args.backend,
            model_override=args.model,
            extra_hotwords=extra_hw,
            num_speakers=args.num_speakers,
            do_summary=not args.no_summary,
            do_correct=not args.no_correct,
            mix=args.mix,
            only_track=args.only_track,
        )
    except Exception as e:
        LOG.error("%s", e)
        return 1

    LOG.info("文字稿：%s", res["transcript_path"])
    if res["summary_path"]:
        LOG.info("总结：%s", res["summary_path"])

    if not args.quiet:
        # 直接把结果打到控制台，方便在 PowerShell / cmd 里看
        print("\n" + "=" * 60)
        print("文字稿")
        print("=" * 60)
        for u in res["utterances"]:
            print(f"[{fmt_ts(u['start'])}] {u['speaker']}：{u['text']}")
        if res.get("summary"):
            print("\n" + "=" * 60)
            print("会议纪要")
            print("=" * 60)
            print(res["summary"])
        elif res.get("summary_error"):
            print(f"\n（{res['summary_error']}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
