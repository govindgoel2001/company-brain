"""Read-only, allowlisted sources under VESPER_WORK_ROOT. Never resolves client input to a path."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from store import snippet

SOURCE_ID_RE = re.compile(r"[0-9a-f]{16}")
PATTERNS = (
    ("context", "NOW.md", "now"), ("context", "today.md", "today"),
    ("context/notes", "*.md", "note"), ("context/ledgers", "*.md", "ledger"),
    ("lanes", "*.md", "lane"), ("radar/reports", "*.md", "radar"),
    ("shared-memory", "memories.jsonl", "memory"),
    ("skills", "*/SKILL.md", "skill"),
    ("skills", "*/references/*.md", "reference"),
    ("projects", "*/*.md", "project"), ("projects", "*/*.txt", "project"),
    ("context", "README.md", "index"),
)
MAX_BYTES = 512_000
MAX_FILES = 500


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _render_memory(raw: str) -> str:
    out = []
    for line in raw.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            body = next((obj[k] for k in ("content", "text", "memory") if isinstance(obj.get(k), str)), None)
            out.append("- " + (body if body is not None else json.dumps(obj, ensure_ascii=False)))
        else:
            out.append("- " + json.dumps(obj, ensure_ascii=False))
    return "\n".join(out)


def _title(text: str, path: Path, kind: str) -> str:
    if kind == "import":
        return path.stem
    if kind == "skill":
        return path.parent.name.replace("-", " ").title()
    if kind == "lane":
        return path.stem
    if kind == "memory":
        return "Shared memory"
    for line in text.splitlines()[:40]:
        if line.startswith("# "):
            return line[2:].strip()[:120] or path.stem
    return path.stem


class Sources:
    patterns = PATTERNS

    def __init__(self, root: str | Path | None):
        self.root = Path(root).resolve() if root else None

    def _inside(self, p: Path) -> bool:
        try:
            return p.resolve(strict=True).is_relative_to(self.root)
        except (OSError, RuntimeError):
            return False

    def _ok_file(self, p: Path) -> bool:
        try:
            return (not p.is_symlink() and p.is_file() and p.resolve(strict=True) == p and self._inside(p)
                    and p.stat().st_size <= MAX_BYTES)
        except OSError:
            return False

    def _scan(self) -> dict[str, tuple[Path, str]]:
        out: dict[str, tuple[Path, str]] = {}
        if not self.root or not self.root.is_dir():
            return out
        for sub, pat, kind in self.patterns:
            d = self.root.joinpath(*sub.split("/"))
            if not d.is_dir() or not self._inside(d):
                continue
            for p in sorted(d.glob(pat)):
                if len(out) >= MAX_FILES:
                    return out
                if self._ok_file(p):
                    rel = p.relative_to(self.root).as_posix()
                    out[hashlib.sha256(rel.encode()).hexdigest()[:16]] = (p, kind)
        return out

    def _read(self, p: Path, kind: str) -> str | None:
        if not self._ok_file(p):  # re-check at read time
            return None
        try:
            with open(p, "rb") as f:
                raw = f.read(MAX_BYTES).decode("utf-8", "replace")
        except OSError:
            return None
        return redact(_render_memory(raw) if kind == "memory" else raw)

    def _updated(self, p, kind):
        return _iso(p.stat().st_mtime)

    def list(self) -> list[dict]:
        items = []
        for sid, (p, kind) in self._scan().items():
            text = self._read(p, kind)
            if text is None:
                continue
            try:
                items.append({"id": sid, "title": _title(text, p, kind), "kind": kind, "updated": self._updated(p, kind)})
            except OSError:
                continue
        return sorted(items, key=lambda s: s["updated"], reverse=True)

    def get(self, sid: str) -> dict | None:
        if not isinstance(sid, str) or not SOURCE_ID_RE.fullmatch(sid):
            return None
        entry = self._scan().get(sid)
        if not entry:
            return None
        p, kind = entry
        text = self._read(p, kind)
        if text is None:
            return None
        return {"id": sid, "title": _title(text, p, kind), "kind": kind, "text": text}

    def search(self, q: str, limit: int = 25) -> list[dict]:
        hits = []
        for sid, (p, kind) in self._scan().items():
            text = self._read(p, kind) or ""
            title = _title(text, p, kind)
            if q.lower() in text.lower() or q.lower() in title.lower():
                hits.append({"sourceId": sid, "title": title, "snippet": snippet(text, q)})
                if len(hits) >= limit:
                    break
        return hits


def redact(text):
    text = re.sub(r"(?i)\b(?:sk-[\w-]{15,}|gh[pousr]_[\w-]{18,}|xox[baprs]-[\w-]{12,}|AIza[\w-]{30,}|\d{7,12}:[\w-]{30,}|tskey-[\w-]{15,})", "[redacted]", text)
    return re.sub(r"(?i)\b(bearer\s+|(?:\w*(?:api_key|password|secret|access_token|bot_token))[\x22']?\s*[:=]\s*[\x22']?)[^\s\x22']{6,}", r"\1[redacted]", text)
