import threading
import time
import uuid

from conftest import BASE, gate, make_app, make_cfg, post, wait_idle
from starlette.testclient import TestClient

import server
import store as S


def test_state_contract(client):
    s = client.get("/api/state").json()
    assert set(s) == {"rooms", "agents", "devices", "sources", "mode", "apps", "displayName", "address"}
    assert s["mode"] == "local"
    [r] = s["rooms"]
    assert r["name"] == "General" and r["count"] == 0 and r["preview"] == "" and r["agent"] == ""
    assert isinstance(r["id"], str) and r["updated"].endswith("Z")
    assert [a["id"] for a in s["agents"]] == ["note", "codex", "claude", "gemini", "grok", "hermes"]
    assert all(set(a) == {"id", "name", "available", "detail"} for a in s["agents"])
    assert s["agents"][0]["available"] is True
    assert s["devices"] == [{"name": "vps", "os": "linux", "online": True}]
    assert all(set(x) == {"id", "title", "kind", "updated"} for x in s["sources"])
    assert {x["kind"] for x in s["sources"]} == {"now", "note", "lane", "memory"}


def test_create_room_and_recent_order(client):
    r = client.post("/api/rooms", json={"name": "  Ideas "})
    assert r.status_code == 201
    rid = r.json()["id"]
    assert [x["name"] for x in client.get("/api/state").json()["rooms"]][0] == "Ideas"
    time.sleep(0.01)
    post(client, "general", "hello", "note")
    rooms = client.get("/api/state").json()["rooms"]
    assert [x["name"] for x in rooms] == ["General", "Ideas"]
    assert rooms[0]["preview"] == "hello" and rooms[0]["count"] == 1
    assert client.get(f"/api/rooms/{rid}").json() == {"id": rid, "name": "Ideas", "agent": "", "messages": []}


def test_note_is_local_no_ai(client, fakes):
    r = post(client, "general", "remember milk", "note")
    assert r.status_code == 202
    assert r.json()["replyId"] is None and r.json()["status"] == "done"
    [m] = client.get("/api/rooms/general").json()["messages"]
    assert (m["role"], m["agent"], m["status"], m["text"]) == ("note", "note", "done", "remember milk")
    assert all(not f.prompts for f in fakes.values())


def test_ai_turn_handoff_and_room_isolation(client, fakes):
    other = client.post("/api/rooms", json={"name": "Other"}).json()["id"]
    post(client, other, "other-room secret", "note")
    assert post(client, "general", "first question", "claude").status_code == 202
    wait_idle(client, "general")
    post(client, "general", "a saved note", "note")
    post(client, "general", "second question", "codex")
    room = wait_idle(client, "general")
    p = fakes["codex"].prompts[-1]
    for s in ("first question", "claude reply", "a saved note", "second question"):
        assert s in p
    assert p.index("first question") < p.index("claude reply") < p.index("second question")
    assert "other-room" not in p
    assert [m["role"] for m in room["messages"]] == ["user", "assistant", "note", "user", "assistant"]
    assert room["messages"][-1] | {"id": "", "created": ""} == {
        "id": "", "created": "", "role": "assistant", "agent": "codex", "text": "codex reply",
        "status": "done", "sources": []}
    assert room["agent"] == "codex"
    assert client.get(f"/api/rooms/{other}").json()["messages"][0]["text"] == "other-room secret"


def test_duplicate_request_never_reruns(client, fakes):
    rid = str(uuid.uuid4())
    a = post(client, "general", "once", rid=rid)
    wait_idle(client, "general")
    b = post(client, "general", "once", rid=rid)
    assert a.status_code == 202 and b.status_code == 200
    assert b.json()["duplicate"] and b.json()["messageId"] == a.json()["messageId"]
    assert b.json()["replyId"] == a.json()["replyId"] and b.json()["status"] == "done"
    assert len(fakes["claude"].prompts) == 1
    assert len(client.get("/api/rooms/general").json()["messages"]) == 2
    assert post(client, "general", "different", rid=rid).status_code == 409
    other = client.post("/api/rooms", json={"name": "x"}).json()["id"]
    assert post(client, other, "once", rid=rid).status_code == 409


def test_concurrent_duplicates_single_run(client, fakes):
    g = gate(fakes["claude"])
    rid, results = str(uuid.uuid4()), []
    ts = [threading.Thread(target=lambda: results.append(post(client, "general", "race", rid=rid))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    g.set()
    wait_idle(client, "general")
    assert sorted(r.status_code for r in results) == [200] * 5 + [202]
    assert len({r.json()["messageId"] for r in results}) == 1
    assert len(fakes["claude"].prompts) == 1


def test_busy_room_conflict_and_other_room_free(client, fakes):
    g = gate(fakes["claude"])
    assert post(client, "general", "slow", "claude").status_code == 202
    r = post(client, "general", "too soon", "gemini")
    assert r.status_code == 409 and "busy" in r.json()["error"]
    assert post(client, "general", "note too", "note").status_code == 409
    other = client.post("/api/rooms", json={"name": "Free"}).json()["id"]
    assert post(client, other, "parallel ok", "gemini").status_code == 202
    g.set()
    wait_idle(client, "general")
    assert post(client, "general", "now ok", "gemini").status_code == 202
    texts = [m["text"] for m in wait_idle(client, "general")["messages"]]
    assert "too soon" not in texts


def test_failure_preserves_text(client, fakes):
    fakes["claude"].fail = "claude exited with code 1: rate limited"
    post(client, "general", "keep me", "claude")
    user, reply = wait_idle(client, "general")["messages"]
    assert user["text"] == "keep me" and user["status"] == "done"
    assert reply["status"] == "error" and "rate limited" in reply["text"]


def test_unavailable_agent_reports_reason(client, fakes):
    fakes["grok"].available = False
    post(client, "general", "hi grok", "grok")
    reply = wait_idle(client, "general")["messages"][1]
    assert reply["status"] == "error" and "grok fake detail" in reply["text"]
    assert fakes["grok"].prompts == []


def test_restart_marks_interrupted_and_persists(env, fakes):
    cfg = make_cfg(env)
    st = S.Store(cfg.data_dir / "vesper.db")
    st.submit("general", str(uuid.uuid4()), "unfinished?", "claude", [])
    st.db.close()  # simulated crash with a pending reply
    with TestClient(make_app(env, fakes), base_url=BASE, headers={"Origin": BASE}) as c:
        msgs = c.get("/api/rooms/general").json()["messages"]
        assert msgs[0]["text"] == "unfinished?"
        assert msgs[1]["status"] == "error" and "Interrupted" in msgs[1]["text"]
        rid = c.post("/api/rooms", json={"name": "Keep"}).json()["id"]
    with TestClient(make_app(env, fakes), base_url=BASE) as c:
        assert c.get(f"/api/rooms/{rid}").json()["name"] == "Keep"
        assert fakes["claude"].prompts == []


def test_shutdown_mid_turn_marks_interrupted(env, fakes):
    gate(fakes["claude"])
    fakes["claude"].gate_timeout = 1.5  # executor shutdown may wait for the worker thread
    with TestClient(make_app(env, fakes), base_url=BASE, headers={"Origin": BASE}) as c:
        post(c, "general", "long job", "claude")
        assert c.get("/api/rooms/general").json()["messages"][1]["status"] == "pending"
    with TestClient(make_app(env, fakes), base_url=BASE) as c:
        reply = c.get("/api/rooms/general").json()["messages"][1]
    assert reply["status"] == "error"


def test_validation_errors_are_json(client):
    cases = [
        client.post("/api/rooms/general/messages", content=b"{bad", headers={"Content-Type": "application/json"}),
        client.post("/api/rooms/general/messages", json=[1, 2]),
        post(client, "general", ""),
        post(client, "general", "x" * 20001),
        post(client, "general", "hi", agent="gpt5"),
        client.post("/api/rooms/general/messages", json={"text": "hi", "agent": "note", "requestId": "nope"}),
        post(client, "general", "hi", sources=["0" * 16] * 4),
        post(client, "general", "hi", sources=["0" * 16]),
        post(client, "general", "hi", sources=["../../etc/passwd"]),
        client.post("/api/rooms", json={"name": ""}),
        client.post("/api/rooms", json={"name": "bad\nname"}),
        client.get("/api/search?q="),
    ]
    for r in cases:
        assert r.status_code == 400, r.text
        assert set(r.json()) == {"error"}
    big = client.post("/api/rooms", content=b"{" + b" " * 300_000 + b"}", headers={"Content-Type": "application/json"})
    assert big.status_code == 413 and "error" in big.json()
    assert post(client, "nope", "hi").status_code == 404


def test_malicious_ids_and_unknown_routes(client):
    for path in ["/api/rooms/..%2F..%2Fserver.py", "/api/rooms/" + "a" * 65, "/api/rooms/1'%20OR%20'1'='1",
                 "/api/sources/..%2Fsecret.md", "/api/sources/zzzzzzzzzzzzzzzz", "/api/sources/" + "0" * 16,
                 "/api/nope", "/api/rooms/general/../../x"]:
        r = client.get(path)
        assert r.status_code == 404, path
        assert set(r.json()) == {"error"}
    r = client.delete("/api/rooms/general", headers={"Content-Type": "application/json"})
    assert r.status_code == 405 and "error" in r.json()


def test_source_snapshot_durable_across_handoff(client, fakes, env):
    src = next(s for s in client.get("/api/state").json()["sources"] if s["kind"] == "note")
    assert client.get(f"/api/sources/{src['id']}").json() == {"title": "Alpha note", "text": "# Alpha note\nzebra facts", "kind": "note"}
    post(client, "general", "use it", "claude", sources=[src["id"]])
    room = wait_idle(client, "general")
    assert room["messages"][0]["sources"] == [src["id"]]
    assert "zebra facts" in fakes["claude"].prompts[-1]
    (env.work / "context/notes/alpha.md").unlink()
    r = client.get(f"/api/sources/{src['id']}")
    assert r.status_code == 200 and "zebra facts" in r.json()["text"]
    post(client, "general", "again", "gemini")
    wait_idle(client, "general")
    assert "zebra facts" in fakes["gemini"].prompts[-1]


def test_search_rooms_and_sources(client):
    post(client, "general", "the Quokka plan", "note")
    hits = client.get("/api/search", params={"q": "quokka"}).json()["hits"]
    assert hits == [{"roomId": "general", "title": "General", "snippet": "the Quokka plan"}]
    hits = client.get("/api/search", params={"q": "owl"}).json()["hits"]
    assert [h["title"] for h in hits] == ["Shared memory"] and "sourceId" in hits[0]
    assert client.get("/api/search", params={"q": "TOP SECRET"}).json()["hits"] == []
    assert client.get("/api/search", params={"q": "100%_"}).json()["hits"] == []


def test_lazy_app_import_has_no_side_effects():
    assert "app" not in vars(server)
