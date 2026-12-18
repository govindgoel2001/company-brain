import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient  # noqa: E402

import providers as P  # noqa: E402
import server  # noqa: E402

BASE = "http://127.0.0.1:8765"
AI = ("codex", "claude", "gemini", "grok", "hermes")


class FakeProvider(P.Provider):
    status_ttl = 0

    def __init__(self, id, available=True, fail=None):
        super().__init__(runner=None)
        self.id, self.name, self.available, self.fail = id, id.title(), available, fail
        self.prompts, self.gate, self.gate_timeout = [], None, 10

    def check(self):
        return self.available, f"{self.id} fake detail"

    def run(self, prompt):
        self.prompts.append(prompt)
        if self.gate:
            self.gate.wait(self.gate_timeout)
        if self.fail:
            raise P.ProviderError(self.fail)
        return f"{self.id} reply"


@pytest.fixture
def env(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    for n in ("index.html", "style.css", "app.js", "sw.js", "manifest.webmanifest", "icon.svg",
              "desk.js", "desk.css", "team.html", "team.js", "team.css"):
        (web / n).write_text(f"/* {n} */")
    work = tmp_path / "work"
    files = {
        "context/NOW.md": "# Now\nship vesper",
        "context/notes/alpha.md": "# Alpha note\nzebra facts",
        "context/notes/skip.txt": "not allowed",
        "lanes/l1.md": "lane text",
        "shared-memory/memories.jsonl": '{"content":"remember the owl"}\nnot json\n',
        "secret.md": "TOP SECRET",
    }
    for rel, body in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_bytes(body.encode())  # no CRLF translation on Windows
    return SimpleNamespace(tmp=tmp_path, web=web, work=work)


def make_cfg(env, **kw):
    kw.setdefault("loopback_clients", frozenset({"testclient", "127.0.0.1"}))
    return server.Config(data_dir=env.tmp / "data", web_dir=env.web, work_root=str(env.work), **kw)


def make_app(env, fakes, **kw):
    return server.create_app(make_cfg(env, **kw), providers=fakes,
                             devices=lambda: [{"name": "vps", "os": "linux", "online": True}])


@pytest.fixture
def fakes():
    return {k: FakeProvider(k) for k in AI}


@pytest.fixture
def client(env, fakes):
    with TestClient(make_app(env, fakes), base_url=BASE, headers={"Origin": BASE}) as c:
        yield c


def post(c, room, text, agent="claude", rid=None, sources=None, **kw):
    body = {"text": text, "agent": agent, "requestId": rid or str(uuid.uuid4())}
    if sources is not None:
        body["sources"] = sources
    return c.post(f"/api/rooms/{room}/messages", json=body, **kw)


def wait_idle(c, room, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        r = c.get(f"/api/rooms/{room}").json()
        if all(m["status"] != "pending" for m in r["messages"]):
            return r
        time.sleep(0.02)
    raise AssertionError("room still pending")


def gate(fake):
    fake.gate = threading.Event()
    return fake.gate
