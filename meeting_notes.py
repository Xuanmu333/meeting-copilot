"""Bounded structured notes with resumable, meeting-local checkpoints."""
import hashlib
import json
from pathlib import Path
import re
import threading
import shutil

from meeting_wiki import atomic

_write_lock = threading.Lock()


def save_notes(directory, notes, meta):
    from insights import struct_to_markdown
    root = Path(directory)
    content = struct_to_markdown(notes, meta)
    with _write_lock:
        for suffix in ("json", "md"):
            previous = root / f"summary.{suffix}"
            if previous.exists() and previous.stat().st_size:
                atomic(root / f"summary.previous.{suffix}", previous.read_text(encoding="utf-8"))
        atomic(root / "summary.md", content)
        atomic(root / "summary.json", json.dumps(notes, ensure_ascii=False, indent=2))
        shutil.rmtree(root / ".note-parts", ignore_errors=True)
        (root / "notes-pending.json").unlink(missing_ok=True)


def split_text(text, limit):
    start = 0
    while len(text) - start > limit:
        end = start + limit
        boundary = text.rfind("\n", start + limit // 2, end)
        if boundary >= 0:
            end = boundary + 1
        yield text[start:end]
        start = end
    if start < len(text):
        yield text[start:]


def combine(parts):
    result = {"overview": "\n".join(p["overview"] for p in parts)}
    for key in ("topics", "decisions", "actions", "risks", "participants"):
        rows = []
        for part in parts:
            for row in part.get(key) or []:
                if row not in rows:
                    rows.append(row)
        result[key] = rows
    return result


def generate(client, prompt, text, directory, say):
    if not text.strip():
        raise ValueError("No transcript available.")
    limit = min(client.max_input_chars, getattr(client, "note_chars", 3200))
    if limit < 1:
        raise ValueError("Invalid notes input limit.")
    fingerprint = [getattr(client, "model", ""), getattr(client, "base_url", ""), prompt, text]
    digest = hashlib.sha256(json.dumps(fingerprint, ensure_ascii=False).encode()).hexdigest()
    root = Path(directory) if directory else None
    cache = root / ".note-parts" / digest if root else None
    parts = list(split_text(text, limit))

    def request(chunk, tokens):
        raw = client.chat([{"role": "system", "content": prompt},
                           {"role": "user", "content": chunk}], max_tokens=tokens)
        raw = (raw or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I)
        try:
            obj = json.loads(raw)
        except ValueError:
            raise ValueError("Invalid or empty notes") from None
        if not isinstance(obj, dict) or not isinstance(obj.get("overview"), str) or not obj["overview"].strip():
            raise ValueError("Empty overview")
        for key in ("topics", "decisions", "actions", "risks", "participants"):
            if obj.get(key) is not None and not isinstance(obj[key], list):
                raise ValueError("Invalid notes schema")
        return obj

    def process(chunk, depth=0):
        key = hashlib.sha256(chunk.encode()).hexdigest()
        path = cache / (key + ".json") if cache else None
        if path and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        try:
            obj = request(chunk, max(768, 2048 >> depth))
        except (ValueError, RuntimeError) as exc:
            if depth >= 4 or len(chunk) < 2 or not re.search(
                    r"context|token limit|too long|too large|超长|上下文|413|empty|incomplete or invalid output|invalid notes|truncated|maximum length",
                    str(exc), re.I):
                raise
            if len(chunk) < 256:
                return request(chunk, 768)
            say("Reducing the notes batch size…")
            children = list(split_text(chunk, (len(chunk) + 1) // 2))
            obj = combine([process(c, depth + 1) for c in children])
        if path:
            atomic(path, json.dumps(obj, ensure_ascii=False))
        return obj

    done = []
    for i, chunk in enumerate(parts, 1):
        say(f"Generating notes {i}/{len(parts)}…")
        if root:
            atomic(root / "notes-pending.json", json.dumps({"completed": i-1, "total": len(parts)}))
        try:
            done.append(process(chunk))
        except Exception as exc:
            raise RuntimeError(f"Notes stopped at {i}/{len(parts)}. Transcript retained. "
                               "Check the AI connection and retry Generate notes to resume.") from exc
    if root:
        atomic(root / "notes-pending.json", json.dumps({"completed": len(done), "total": len(parts)}))
    result = combine(done)
    if len(done) > 1:
        # Consolidate only the overview. Never discard detailed decisions or tasks.
        overview = result["overview"]
        for _ in range(6):
            groups = list(split_text(overview, limit))
            try:
                shorter = "\n".join(process(g)["overview"] for g in groups)
            except (ValueError, RuntimeError):
                break
            if len(shorter) >= len(overview):
                break
            overview = shorter
            if len(groups) == 1:
                break
        result["overview"] = overview
    return result
