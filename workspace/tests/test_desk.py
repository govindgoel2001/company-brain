"""Synthetic owner, collaborator and connector contracts. No provider or mail requests."""
import uuid

import pytest
from starlette.exceptions import HTTPException
from starlette.testclient import TestClient

import connectors as C
import providers as P
from conftest import BASE, make_app, post, wait_idle


def update(c, action, **fields):
    return c.post("/api/desk", json=dict(action=action, **fields))


def files(c):
    return c.get("/api/desk").json()["files"]


def test_library_tracks_only_actual_actions(client, env):
    path = env.work / "projects" / "Workshop" / "intro.txt"
    path.parent.mkdir(parents=True)
    path.write_text("workshopintro")
    f = next(f for f in files(client) if f["file"] == "intro.txt")
    assert f["events"] == [] and f["project"] == "Workshop"
    sid = f["id"]
    assert client.get("/api/sources/"+sid).is_success
    assert post(client, "general", "note", "note", sources=[sid]).is_success
    assert update(client,"file",id=sid,project="Design",pinned=True).is_success
    f = next(f for f in files(client) if f["id"] == sid)
    assert {e["action"] for e in f["events"]} == {"attached","opened"}
    assert f["pinned"] and f["project"] == "Design"
    assert update(client,"forget",id=sid).status_code == 400
    assert path.read_text() == "workshopintro"


def test_mail_preview_import_retrieval_and_removal(client, fakes):
    body = ("Subject: Pilot\nFrom: mail@example.test\nContent-Type: text/html\n\n"
            "<script>unwanted()</script><p>orchidpilot</p><img src='example.test'>")
    rows = update(client,"preview",name="message.eml",body=body).json()["rows"]
    assert "orchidpilot" in rows[0]["body"] and "unwanted" not in rows[0]["body"]
    assert not [f for f in files(client) if f["kind"] == "import"]
    for added in (1,0):
        r = update(client,"import",project="Pilot",rows=rows).json()
        assert r == {"added":added, "skipped":1-added}
    f, = [f for f in files(client) if f["kind"] == "import"]
    assert client.get("/api/search?q=orchidpilot").json()["hits"][0]["sourceId"] == f["id"]
    r = client.post("/api/rooms/general/messages",json={"text":"orchidpilot","agent":"claude",
                    "requestId":str(uuid.uuid4()),"options":{"recall":True}})
    assert r.is_success
    wait_idle(client,"general")
    assert 'From mail@example.test' in fakes["claude"].prompts[-1]
    assert next(v for v in files(client) if v["id"]==f["id"])["events"][0]["action"]=="retrieved"
    assert update(client,"forget",id=f["id"]).is_success
    assert not [f for f in files(client) if f["kind"] == "import"]
    assert client.get("/api/sources/"+f["id"]).status_code==404


def test_batch_is_atomic(client):
    rows = update(client,"preview",name="test.csv",body="Subject,Body\nFirst,one\nSecond,two").json()["rows"]
    assert len(rows)==2
    assert update(client,"import",project="Mail",rows=rows+[{}]).status_code==400
    assert not [f for f in files(client) if f["kind"]=="import"]
    for name,body in [("bad.json","{"),("bad.exe","a"),("bad.md","a"*60001)]:
        assert update(client,"preview",name=name,body=body).status_code in (400,413)


def test_all_successful_model_calls_count_once(client, fakes):
    fakes["claude"].run=lambda _: P.Reply("answer",{"input_tokens":55,"output_tokens":4,"cached_input_tokens":10})
    payload={"agent":"claude","requestId":str(uuid.uuid4()),"text":"hello","options":{"tools":True}}
    for _ in range(2):
        assert client.post("/api/rooms/general/messages",json=payload).is_success
        wait_idle(client,"general")
    post(client,"general","hi","codex")
    wait_idle(client,"general")
    post(client,"general","no model","note")
    rows={r["agent"]:r for r in client.get("/api/desk").json()["usage"]["calls"]}
    assert set(rows)=={"claude","codex"}
    assert rows["claude"]["calls"]==2 and rows["claude"]["total"]==118 and rows["claude"]["cached"]==20
    assert rows["codex"]["reported"]==0 and rows["codex"]["total"] is None


def test_billing_units_and_rollover(client):
    r=dict(service="Example",month="2025-01",plan="Starter",fee="10.00",spend="2.08",budget="15",tokens=120,allowance=220)
    assert update(client,"billing",rows=[r,dict(r,fee="-1")]).status_code==400
    assert not client.get("/api/desk?month=2025-01").json()["usage"]["plans"]
    assert update(client,"billing",rows=[r]).is_success
    rec,=client.get("/api/desk?month=2025-01").json()["usage"]["plans"]
    assert rec["fee"]==1000 and rec["spend"]==208 and rec["tokens"]==120
    next_rec,=client.get("/api/desk?month=2025-02").json()["usage"]["plans"]
    assert next_rec["fee"]==1000 and next_rec["tokens"] is None and next_rec["spend"] is None
    assert client.get("/api/desk?month=2025-13").status_code==400
    assert update(client,"clear",month="2025-01",service="Example").is_success
    assert not client.get("/api/desk?month=2025-01").json()["usage"]["plans"]


def test_private_by_default(client):
    assert client.post("/api/connectors",json={"action":"inventory"}).status_code==403
    assert client.get("/team").status_code==404
    assert update(client,"member",project="A",login="a@example.test",role="reader").status_code==403


def test_project_boundaries_and_revocation(env, fakes):
    origin="https://work.example.test"
    user, peer="owner@example.test","peer@example.test"
    cfg=dict(mode="tailscale",origin=origin,tailscale_user=user,team=True)
    identity="Tailscale-User-Login"
    app=make_app(env,fakes,**cfg)
    with TestClient(app,base_url=origin,headers={"Origin":origin,identity:user}) as c:
        guest={identity:peer}
        def grant(role):
            assert update(c,"member",project="Design",login=peer,role=role).is_success
        def write(action,project="Design",**headers):
            return c.post("/api/board",headers={**guest,**headers},json=dict(action=action,project=project,body="hello"))
        assert c.get("/team",headers=guest).status_code==403
        assert update(c,"publish",project="Design",title="Spec",body="approved").is_success
        assert update(c,"note",project="Other",body="excluded").is_success
        grant("reader")
        for path in ("/team", "/team.js", "/team.css"):
            page = c.get(path,headers=guest)
            assert page.is_success and page.headers["cache-control"]=="no-store"
            assert "content-security-policy" in page.headers
        assert c.get("/team", headers=[(identity,peer),(identity,user)]).status_code==400
        assert c.get("/api/board",headers=guest).json()["items"][0]["body"]=="approved"
        assert write("note").status_code==403
        assert c.get("/api/board?project=Other",headers=guest).status_code==403
        for path in ("/","/api/state","/api/rooms/general","/api/search?q=alpha","/api/desk","/api/connectors","/app.js"):
            assert c.get(path,headers=guest).status_code==403
        grant("contributor")
        assert write("publish").status_code==403 and write("remove").status_code==403
        assert write("note","Other").status_code==403
        assert write("note",Origin="https://other.example.test").status_code==403
        assert write("note").json()["items"][0]["author"]==peer
        assert update(c,"board",project="Design").json()["items"][0]["body"]=="hello"
        grant("remove")
        assert c.get("/api/board",headers=guest).status_code==403
        assert write("note").status_code==403


def test_connector_preview_allowlist(monkeypatch):
    class Host:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def inventory(self):
            return C.clean_servers([{"name":"composio","authStatus":"oAuth","tools":{
                "COMPOSIO_SEARCH_TOOLS":{"description":"must not appear"}}}])
        def call(self,name,args):
            if name=="SEARCH_TOOLS":
                return {"session":{"id":"fixture"}}
            if name=="MANAGE_CONNECTIONS":
                assert all(s["action"]=="list" for s in args["toolkits"])
                return {"results":{"outlook":{"accounts":[dict(id="example-account",status="active")]}}}
            assert name=="MULTI_EXECUTE_TOOL"
            tool,=args["tools"]
            assert tool["account"]=="example-account" and tool["tool_slug"]=="OUTLOOK_LIST_MESSAGES"
            assert tool["arguments"]["top"]==5
            row={"subject":"Recap","body":{"contentType":"html","content":"<b>hello</b>"}}
            return {"results":[{"response":{"data":{"value":[row]}}}]}
    monkeypatch.setattr(C,"Host",Host)
    result=C.connect({"action":"inventory"})
    assert "must not appear" not in str(result) and "example-account" not in str(result)
    req=dict(action="preview",service="outlook",account=result["accounts"]["outlook"][0])
    assert C.connect(req)["rows"][0]["body"].endswith("hello")
    for change in ({"service":"send"},{"account":"unknown"},{"action":"send"}):
        with pytest.raises(HTTPException):
            C.connect({**req,**change})


def test_demo_bridge_disabled_even_with_host_setting(env, fakes):
    with TestClient(make_app(env,fakes,demo=True,codex_mcp=True,team=True),base_url=BASE,headers={"Origin":BASE}) as c:
        assert c.post("/api/connectors",json={"action":"inventory"}).status_code==403
        assert not c.get("/api/desk").json()["sharing"]
