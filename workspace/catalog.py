"""Explicit company records and optional read-only exports. Never follow vault links."""
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from providers import ProviderError
from sources import Sources, MAX_FILES


class Records(Sources):
    patterns = (
        (".", "NOW.md", "priorities"), (".", "decisions.md", "decision"),
        ("state", "*.md", "ledger"), ("state/archive", "*.md", "archive"),
        ("departments", "*.md", "brief"), ("handoff", "*.md", "handoff"),
        (".claude/skills", "*/SKILL.md", "skill"),
    )


class Apps(Sources):
    patterns = (("apps", "*.md", "app"), ("apps", "*.json", "app"))

    def _files(self):
        return {sid: p for sid,(p,kind) in self._scan().items()
                if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}", p.stem)}

    def labels(self):
        return {sid: p.stem.replace("_", " ").replace("-", " ").title()
                for sid, p in self._files().items()}

    def __call__(self, sid, query=""):
        path = self._files().get(sid)
        text = self._read(path, "app") if path else None
        if text is None:
            raise ProviderError("This view is unavailable. Refresh the workspace.")
        if not text.strip():
            return "No saved records."
        return text[:20000] + ("\n[Preview shortened]" if len(text) > 20000 else "")


@dataclass(frozen=True)
class SavedDocument:
    sid: str
    stem: str
    updated: str


class Catalog(Sources):
    def __init__(self, exports, repo=None, store=None):
        super().__init__(exports)
        self.records = Records(repo)
        self.apps = Apps(exports)
        self.store = store

    def _scan(self):
        # Keep IDs stable when the checkout moves and distinct across the two roots.
        docs = {hashlib.sha256(("brain:" + sid).encode()).hexdigest()[:16]: entry
                for sid, entry in self.records._scan().items()}
        for sid, entry in super()._scan().items():
            if len(docs) >= MAX_FILES:
                break
            docs[sid] = entry
        if self.store:
            for row in self.store.q("SELECT sid,title,created FROM imports"):
                docs[row["sid"]] = SavedDocument(*row), "import"
        return docs

    def _updated(self, p, kind):
        return p.updated if isinstance(p, SavedDocument) else super()._updated(p, kind)

    def _read(self, p: Path | SavedDocument, kind):
        if isinstance(p, SavedDocument):
            rows = self.store.q("SELECT body FROM imports WHERE sid=?", (p.sid,))
            return rows[0][0] if rows else None
        if self.root and p.is_relative_to(self.root):
            return super()._read(p, kind)
        return self.records._read(p, kind)
