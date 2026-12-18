import json
import uuid
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import providers as P
from catalog import Catalog
from conftest import BASE, make_app, wait_idle
from server import Config, create_app

EXAMPLE = Path(__file__).resolve().parents[1] / "example"


def test_catalog_reads_only_router_records(tmp_path):
    repo = tmp_path / "brain"
    files = ["state/design.md", "state/archive/design.md", "departments/design.md",
             "handoff/2026-01-01.md", "decisions.md", "NOW.md", ".claude/skills/design/SKILL.md"]
    for name in files + ["vaults/private.md", ".env", "state/cache.txt", "var/threads.json", "draft.md"]:
        p = repo / name
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(name, encoding="utf-8")
    c = Catalog(repo / "workspace/data", repo)
    assert {c.get(s["id"])["text"] for s in c.list()} == set(files)
    assert len(c.search("design")) == 4


def test_demo_never_contacts_models_or_devices(tmp_path, monkeypatch):
    def unexpected(*args):
        pytest.fail("demo must never use external providers")
    monkeypatch.setattr(P, "tailscale_devices", unexpected)
    cfg = Config(demo=True, work_root=str(EXAMPLE), data_dir=tmp_path, loopback_clients={"testclient"})
    with TestClient(create_app(cfg), base_url=BASE, headers={"Origin": BASE}) as c:
        state = c.get("/api/state").json()
        assert not state["devices"]
        assert [a["id"] for a in state["agents"] if a["available"]] == ["note"]
        assert {x["title"] for x in state["sources"] if x["kind"]=="lane"} == {"main","main-posted","design"}
        app, = state["apps"]
        view = c.post("/api/tool", json={"name":app}).json()
        assert json.loads(view["text"])[0]["status"]=="Ready for review"
        assert c.post("/api/tool", json={"name":"../outside"}).status_code==400


def test_explicit_view_gets_one_call_and_saved_evidence(env, fakes):
    file = env.work / "apps" / "project.md"
    file.parent.mkdir()
    file.write_text("ORCHID", encoding="utf-8")
    with TestClient(make_app(env,fakes),base_url=BASE,headers={"Origin":BASE}) as c:
        state = c.get("/api/state").json()
        app, = state["apps"]
        assert not c.get("/api/search?q=ORCHID").json()["hits"]
        payload = {"text":"Review the release","agent":"codex","requestId":str(uuid.uuid4()),"options":{"app":app}}
        assert c.post("/api/rooms/general/messages",json=payload).status_code==202
        msg = wait_idle(c,"general")["messages"][-1]
        assert len(fakes["codex"].prompts)==1 and "ORCHID" in fakes["codex"].prompts[0]
        file.write_text("AMBER", encoding="utf-8")
        evidence = c.get("/api/sources/"+msg["sources"][0]+"?message="+msg["id"]).json()
        assert "ORCHID" in evidence["text"] and "AMBER" not in evidence["text"]


def test_providers_require_configuration(tmp_path):
    p=P.default_providers(Config())
    assert not any(p[name].check()[0] for name in ("grok","gemini","hermes"))
    fake = tmp_path / "fake"
    fake.write_text("{}", encoding="utf-8")
    g=P.RestrictedGemini(str(fake),str(fake),True)
    assert not g.check()[0]
    settings=EXAMPLE/"restricted-settings.json"
    assert P.RestrictedGemini(str(fake),str(settings),True).check()[0]
    assert not P.Hermes(str(fake)).check()[0]
