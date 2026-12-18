"""Plain-text previews and bounded, idempotent import into owner-only storage."""
import csv
import hashlib
import io
import json
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path

from starlette.exceptions import HTTPException

from sources import redact
from store import now
from team import label


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head"):
            self.skip += 1
        if tag in ("p", "li", "div", "br", "tr"):
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)


def plain(markup):
    parser = PlainText()
    parser.feed(markup)
    parser.close()
    return "\n".join(line.strip() for line in "".join(parser.text).splitlines() if line.strip())


def document(title, body):
    if not isinstance(body, str) or not isinstance(title, str) or not body.strip() or "\x00" in body:
        raise HTTPException(400, "Choose a non-empty text document.")
    title = " ".join(title.split())[:120] or "Untitled"
    if len(body) > 60000:
        raise HTTPException(413, "Split documents over 60,000 characters into smaller files.")
    return {"title": redact(title), "body": redact(body.strip())}


def preview(data):
    name, raw = data.get("name"), data.get("body")
    if not isinstance(name, str) or not isinstance(raw, str) or "\ufffd" in raw:
        raise HTTPException(400, "Use a UTF-8 text export.")
    raw = raw.lstrip("\ufeff")
    ext = Path(name).suffix.lower()
    if ext not in (".eml", ".md", ".txt", ".csv", ".json"):
        raise HTTPException(400, "Supported files are EML, Markdown, TXT, CSV and JSON.")
    try:
        if ext == ".eml":
            msg = BytesParser(policy=policy.default).parsebytes(raw.encode())
            part = msg.get_body(preferencelist=("plain", "html"))
            if part is None:
                raise ValueError()
            body = part.get_content()
            if part.get_content_type() == "text/html":
                body = plain(body)
            return [document(str(msg.get("Subject") or name),
                             f"From {msg.get('From', '')}\n{msg.get('Date', '')}\n\n{body}")]
        if ext == ".json":
            raw = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
        if ext == ".csv":
            reader = csv.DictReader(io.StringIO(raw))
            if {"Subject", "Body"}.issubset(reader.fieldnames or []):
                rows = []
                for row in reader:
                    if len(rows) >= 100:
                        raise HTTPException(413, "Limit each Outlook CSV to 100 messages.")
                    sender = row.get("From: (Address)") or row.get("From") or ""
                    rows.append(document(row["Subject"], f"From {sender}\n\n{row['Body'] or ''}"))
                return rows
        return [document(name, raw)]
    except (ValueError, TypeError, KeyError, LookupError, RecursionError, csv.Error):
        raise HTTPException(400, "Could not read this export. Check the file format and encoding.")


def ingest(store, data):
    project = label(data.get("project"))
    rows = data.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100 or not all(isinstance(r, dict) for r in rows):
        raise HTTPException(400, "Choose between 1 and 100 items.")
    count = 0
    with store.tx() as db:
        for row in rows:
            doc = document(row.get("title"), row.get("body"))
            key = json.dumps(["import", project, doc["title"], doc["body"]])
            sid = hashlib.sha256(key.encode()).hexdigest()[:16]
            new = db.execute("INSERT OR IGNORE INTO imports VALUES(?,?,?,?)",
                             (sid, doc["title"], doc["body"], now())).rowcount
            if new:
                count += 1
                db.execute("INSERT INTO filing VALUES(?,?,0)", (sid, project))
        if db.execute("SELECT COUNT(*) FROM imports").fetchone()[0] > 500:
            raise HTTPException(409, "Library full. Remove older imports first (500 maximum).")
    return {"added": count, "skipped": len(rows)-count}
