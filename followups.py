"""Local follow-up register. AI suggestions and human updates have separate lifecycles."""
from contextlib import closing
from datetime import date
import hashlib
from pathlib import Path
import sqlite3
import time
import uuid


def _db(root):
    folder = Path(root) / ".meeting-wiki"
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "followups.sqlite3", timeout=8)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS items (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, owner TEXT NOT NULL, due TEXT NOT NULL,
          state TEXT NOT NULL, session TEXT NOT NULL, quote TEXT NOT NULL, start REAL,
          created REAL NOT NULL, version INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS updates (
          item TEXT NOT NULL, version INTEGER NOT NULL, state TEXT NOT NULL, note TEXT NOT NULL,
          session TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(item,version)
        );
    """)
    return db


def _text(value, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError("Enter a valid item or follow-up note.")
    return value.strip()


def _due(value):
    if not isinstance(value, str):
        raise ValueError("Invalid reminder date format.")
    try:
        return date.fromisoformat(value).isoformat() if value else ""
    except ValueError:
        raise ValueError("Enter a valid reminder date.") from None


def validate_session(root, sid):
    if not isinstance(sid, str):
        raise ValueError("Invalid source meeting.")
    if sid and (sid.startswith(".") or "/" in sid or "\\" in sid
                or not (Path(root) / sid).is_dir() or (Path(root) / sid).is_symlink()):
        raise ValueError("Source meeting not found.")
    return sid


def extract(candidates, utterances):
    """Keep only unresolved issues with an unambiguous verbatim source."""
    found = []
    for c in candidates if isinstance(candidates, list) else []:
        if not isinstance(c, dict):
            continue
        title, quote = c.get("title"), c.get("quote")
        if not isinstance(title, str) or not title.strip() or not isinstance(quote, str) or not quote.strip():
            continue
        matches = [u for u in utterances if quote.strip() in u["text"]]
        if len(matches) == 1:
            found.append({"title": title.strip()[:250], "quote": quote.strip(),
                          "start": matches[0].get("start", 0)})
    return found


def add(root, title, sid="", quote="", start=None, owner="", due="", automatic=False):
    sid = validate_session(root, sid)
    title = _text(title, 250, True)
    key = (hashlib.sha256((sid + "\n" + quote).encode()).hexdigest() if automatic else uuid.uuid4().hex)
    with closing(_db(root)) as db, db:
        db.execute("INSERT OR IGNORE INTO items VALUES (?,?,?,?,?,?,?,?,?,0)",
                   (key, title, _text(owner, 100), _due(due), "open", sid, quote, start, time.time()))
    return key


def from_summary(directory, summary):
    directory = Path(directory)
    for row in summary.get("followups", []):
        add(directory.parent, row["title"], directory.name, row["quote"], row["start"], automatic=True)


def change(root, item_id, version, state, note, owner="", due="", sid=""):
    if state not in ("active", "closed"):
        raise ValueError("Invalid follow-up status.")
    note = _text(note, 5000, True)
    sid = validate_session(root, sid)
    with closing(_db(root)) as db, db:
        changed = db.execute("""UPDATE items SET state=?,owner=?,due=?,version=version+1
                                WHERE id=? AND version=? AND state!='closed'""",
                             (state, _text(owner, 100), _due(due), item_id, version))
        if not changed.rowcount:
            raise ValueError("This item has changed. Refresh to see the latest.")
        db.execute("INSERT INTO updates VALUES (?,?,?,?,?,?)",
                   (item_id, version+1, state, note, sid, time.time()))


def items(root):
    if not (Path(root) / ".meeting-wiki" / "followups.sqlite3").exists():
        return []
    with closing(_db(root)) as db, db:
        rows = {r["id"]: dict(r, updates=[]) for r in db.execute(
            "SELECT * FROM items ORDER BY state='closed', due='', due, created DESC")
                if not r["session"] or (Path(root) / r["session"]).is_dir()}
        for e in db.execute("SELECT * FROM updates ORDER BY version"):
            if e["item"] in rows:
                rows[e["item"]]["updates"].append(dict(e))
    return list(rows.values())
