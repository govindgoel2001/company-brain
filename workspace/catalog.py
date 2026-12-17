"""Explicit company records and optional read-only exports. Never follow vault links."""
import hashlib
import re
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


class Catalog(Sources):
    def __init__(self, exports, repo=None):
        super().__init__(exports)
        self.records = Records(repo)
        self.apps = Apps(exports)

    def _scan(self):
        # Keep IDs stable when the checkout moves and distinct across the two roots.
        docs = {hashlib.sha256(("brain:" + sid).encode()).hexdigest()[:16]: entry
                for sid, entry in self.records._scan().items()}
        for sid, entry in super()._scan().items():
            if len(docs) >= MAX_FILES:
                break
            docs[sid] = entry
        return docs

    def _read(self, p: Path, kind):
        if self.root and p.is_relative_to(self.root):
            return super()._read(p, kind)
        return self.records._read(p, kind)
