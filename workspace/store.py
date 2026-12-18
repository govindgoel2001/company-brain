"""sqlite3 persistence for rooms, messages and attached source snapshots."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

INTERRUPTED = "Interrupted: the server stopped before this reply finished. Your message is saved; send again to retry."

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, agent TEXT NOT NULL DEFAULT '',
  created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
  room_id TEXT NOT NULL REFERENCES rooms(id), role TEXT NOT NULL, agent TEXT NOT NULL,
  text TEXT NOT NULL, created TEXT NOT NULL, status TEXT NOT NULL,
  sources TEXT NOT NULL DEFAULT '[]', request_id TEXT UNIQUE, reply_id TEXT);
CREATE INDEX IF NOT EXISTS messages_room ON messages(room_id, seq);
CREATE TABLE IF NOT EXISTS imports(
  sid TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS filing(
  sid TEXT PRIMARY KEY, project TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS activity(sid TEXT, action TEXT, happened TEXT);
CREATE INDEX IF NOT EXISTS recent_activity ON activity(happened, sid);
CREATE TABLE IF NOT EXISTS model_calls(
  agent TEXT, created TEXT, input INTEGER, output INTEGER, cached INTEGER);
CREATE INDEX IF NOT EXISTS calls_by_date ON model_calls(created);
CREATE TABLE IF NOT EXISTS accounts(
  service TEXT, month TEXT, plan TEXT, fee INTEGER, spend INTEGER, tokens INTEGER,
  budget INTEGER, allowance INTEGER, PRIMARY KEY(service, month));
CREATE TABLE IF NOT EXISTS teammates(
  project TEXT, login TEXT, role TEXT, PRIMARY KEY(project, login));
CREATE TABLE IF NOT EXISTS board(
  id INTEGER PRIMARY KEY, project TEXT, author TEXT, title TEXT, body TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS board_project ON board(project,id);
CREATE TABLE IF NOT EXISTS attachments(
  message_id TEXT NOT NULL REFERENCES messages(id), source_id TEXT NOT NULL,
  title TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, captured TEXT NOT NULL,
  PRIMARY KEY(message_id, source_id));
"""


class NotFound(Exception): ...
class Busy(Exception): ...
class Conflict(Exception): ...


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def snippet(text: str, q: str, w: int = 60) -> str:
    i = text.lower().find(q.lower())
    if i < 0:
        return text[: 2 * w].replace("\n", " ")
    s, e = max(0, i - w), min(len(text), i + len(q) + w)
    return ("…" if s else "") + text[s:e].replace("\n", " ") + ("…" if e < len(text) else "")


def _msg(r) -> dict:
    return {"id": r["id"], "role": r["role"], "agent": r["agent"], "text": r["text"],
            "created": r["created"], "status": r["status"], "sources": json.loads(r["sources"])}


class Store:
    def __init__(self, path: Path | str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            for p in ("journal_mode=WAL", "foreign_keys=ON", "busy_timeout=5000"):
                self.db.execute(f"PRAGMA {p}")
            self.db.executescript(SCHEMA)
            if not self.db.execute("SELECT 1 FROM rooms LIMIT 1").fetchone():
                t = now()
                self.db.execute("INSERT INTO rooms VALUES('general','General','',?,?)", (t, t))

    @contextmanager
    def tx(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def track(self, sid, action):
        with self.tx() as db:
            db.execute("INSERT INTO activity VALUES(?,?,?)", (sid, action, now()))

    # --- rooms -----------------------------------------------------------
    def list_rooms(self) -> list[dict]:
        rows = self.q("""SELECT r.id, r.name, r.agent, r.updated,
            (SELECT COUNT(*) FROM messages m WHERE m.room_id=r.id) AS count,
            COALESCE((SELECT text FROM messages m WHERE m.room_id=r.id AND m.text<>''
                      ORDER BY seq DESC LIMIT 1), '') AS preview
            FROM rooms r ORDER BY r.updated DESC, r.rowid DESC""")
        return [{"id": r["id"], "name": r["name"], "updated": r["updated"],
                 "preview": r["preview"][:140], "count": r["count"], "agent": r["agent"]} for r in rows]

    def create_room(self, name: str) -> str:
        rid, t = uuid.uuid4().hex, now()
        with self.tx() as db:
            db.execute("INSERT INTO rooms VALUES(?,?,'',?,?)", (rid, name, t, t))
        return rid

    def get_room(self, room_id: str) -> dict:
        room = self.q("SELECT * FROM rooms WHERE id=?", (room_id,))
        if not room:
            raise NotFound("room not found")
        msgs = self.q("SELECT * FROM messages WHERE room_id=? ORDER BY seq", (room_id,))
        r = room[0]
        messages = [_msg(m) for m in msgs]
        titles = {(a["message_id"], a["source_id"]):a["title"] for a in self.q(
            "SELECT a.message_id,a.source_id,a.title FROM attachments a JOIN messages m ON m.id=a.message_id WHERE m.room_id=?",
            (room_id,))}
        for m in messages:
            if m["sources"]:
                m["labels"] = [titles.get((m["id"], sid),sid) for sid in m["sources"]]
        return {"id": r["id"], "name": r["name"], "agent": r["agent"], "messages": messages}

    # --- turns -----------------------------------------------------------
    def has_request(self, request_id: str) -> bool:
        return bool(self.q("SELECT 1 FROM messages WHERE request_id=?", (request_id,)))

    def submit(self, room_id: str, request_id: str, text: str, agent: str, snapshots: list[dict]) -> dict:
        """Atomically store a user message (or note) and, for AI agents, a pending reply."""
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM rooms WHERE id=?", (room_id,)).fetchone():
                raise NotFound("room not found")
            prev = db.execute("SELECT * FROM messages WHERE request_id=?", (request_id,)).fetchone()
            if prev:
                if (prev["room_id"], prev["text"], prev["agent"]) != (room_id, text, agent):
                    raise Conflict("requestId was already used for a different message")
                status = "done"
                if prev["reply_id"]:
                    status = db.execute("SELECT status FROM messages WHERE id=?", (prev["reply_id"],)).fetchone()[0]
                return {"messageId": prev["id"], "replyId": prev["reply_id"], "status": status, "duplicate": True}
            if db.execute("SELECT 1 FROM messages WHERE room_id=? AND status='pending' LIMIT 1", (room_id,)).fetchone():
                raise Busy("room is busy: wait for the current reply to finish")
            t, mid = now(), uuid.uuid4().hex
            note = agent == "note"
            reply = None if note else uuid.uuid4().hex
            db.execute("INSERT INTO messages(id,room_id,role,agent,text,created,status,sources,request_id,reply_id)"
                       " VALUES(?,?,?,?,?,?,'done',?,?,?)",
                       (mid, room_id, "note" if note else "user", agent, text, t,
                        json.dumps([s["id"] for s in snapshots]), request_id, reply))
            for s in snapshots:
                db.execute("INSERT INTO attachments VALUES(?,?,?,?,?,?)", (mid, s["id"], s["title"], s["kind"], s["text"], t))
            if reply:
                db.execute("INSERT INTO messages(id,room_id,role,agent,text,created,status) VALUES(?,?,'assistant',?,'',?,'pending')",
                           (reply, room_id, agent, t))
            db.execute("UPDATE rooms SET updated=?, agent=CASE WHEN ?='note' THEN agent ELSE ? END WHERE id=?",
                       (t, agent, agent, room_id))
        return {"messageId": mid, "replyId": reply, "status": "done" if note else "pending", "duplicate": False}

    def finish(self, reply_id: str, status: str, text: str) -> None:
        with self.tx() as db:
            cur = db.execute("UPDATE messages SET status=?, text=? WHERE id=? AND status='pending'", (status, text, reply_id))
            if cur.rowcount:
                db.execute("UPDATE rooms SET updated=? WHERE id=(SELECT room_id FROM messages WHERE id=?)", (now(), reply_id))

    def recover_interrupted(self) -> int:
        with self.tx() as db:
            return db.execute("UPDATE messages SET status='error', text=? WHERE status='pending'", (INTERRUPTED,)).rowcount

    def context(self, room_id: str, reply_id: str) -> tuple[list[dict], list[dict]]:
        """Messages before reply_id (chronological) and latest snapshot per attached source."""
        rows = self.q("""SELECT * FROM messages WHERE room_id=? AND seq <
                         (SELECT seq FROM messages WHERE id=?) ORDER BY seq""", (room_id, reply_id))
        atts = self.q("""SELECT a.* FROM attachments a JOIN messages m ON m.id=a.message_id
                         WHERE m.room_id=? AND m.role IN ('user','note') AND m.seq < (SELECT seq FROM messages WHERE id=?)
                         ORDER BY m.seq""", (room_id, reply_id))
        latest = {}
        for a in atts:
            latest.pop(a["source_id"], None)
            latest[a["source_id"]] = {"id": a["source_id"], "title": a["title"], "kind": a["kind"], "text": a["text"]}
        return [_msg(r) for r in rows], list(latest.values())

    def add_evidence(self, reply_id, evidence):
        with self.tx() as db:
            for s in evidence:
                db.execute("INSERT INTO attachments VALUES(?,?,?,?,?,?)",
                           (reply_id, s["id"], s["title"], s["kind"], s["text"], now()))
            db.execute("UPDATE messages SET sources=? WHERE id=?", (json.dumps([s["id"] for s in evidence]), reply_id))

    def snapshot(self, source_id: str, message_id=None) -> dict | None:
        r = self.q("""SELECT a.* FROM attachments a JOIN messages m ON m.id=a.message_id
                      WHERE a.source_id=? AND (? IS NULL OR a.message_id=?) ORDER BY m.seq DESC LIMIT 1""",
                   (source_id, message_id, message_id))
        return {"title": r[0]["title"], "text": r[0]["text"], "kind": r[0]["kind"]} if r else None

    def search(self, q: str, limit: int = 25) -> list[dict]:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        hits: dict[str, dict] = {}
        for r in self.q("SELECT id, name FROM rooms WHERE name LIKE ? ESCAPE '\\'", (like,)):
            hits[r["id"]] = {"roomId": r["id"], "title": r["name"], "snippet": r["name"]}
        for r in self.q("""SELECT r.id, r.name, m.text FROM messages m JOIN rooms r ON r.id=m.room_id
                           WHERE m.text LIKE ? ESCAPE '\\' ORDER BY m.seq DESC LIMIT 500""", (like,)):
            hits.setdefault(r["id"], {"roomId": r["id"], "title": r["name"], "snippet": snippet(r["text"], q)})
        return list(hits.values())[:limit]
