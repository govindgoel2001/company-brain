import asyncio
import json
import uuid
import pytest
import providers as P
from conftest import wait_idle, post
from server import Config,Guard
from sources import Sources,redact



def send(c, text, **options):
    return c.post("/api/rooms/general/messages",json={"requestId":str(uuid.uuid4()),"agent":"codex",
                   "text":text,"options":options})


def test_memory_evidence_scoped(client,fakes):
    assert send(client,"find zebra facts",recall=True).status_code==202
    r=wait_idle(client,"general")
    msg=r["messages"][-1]
    assert "zebra facts" in fakes["codex"].prompts[0] and msg["sources"]
    assert "[1]" in msg["text"]
    url="/api/sources/"+msg["sources"][0]+"?message="
    assert client.get(url+msg["id"]).json()["text"].endswith("zebra facts")
    assert client.get(url+"other").status_code==404
    send(client,"elaborate")
    wait_idle(client,"general")
    assert "# Alpha note" not in fakes["codex"].prompts[-1]


def test_tools_opt_in(client, fakes):
    p=fakes["codex"]
    old=p.run
    p.run=lambda q: '{"tool":"telegram","query":"lane"}' if q.startswith("Select a single") else old(q)
    send(client,"find topic",tools=True)
    r=wait_idle(client,"general")
    assert "lane text" in p.prompts[-1] and "[1]" in r["messages"][-1]["labels"][0]
    p.run=lambda q: '{"tool":"send_email","query":"never"}' if q.startswith("Select a single") else old(q)
    send(client,"check my mail",tools=True)
    wait_idle(client,"general")
    assert "No tool ran" in p.prompts[-1]


@pytest.mark.parametrize("opts",[{"app":"run_shell"},{"tools":"yes"},{"bad":True},{"recall":1}])
def test_no_unknown_tools(client,opts):
    assert send(client,"hello",**opts).status_code==400


def test_skills_read_only(env):
    skill=env.work/"skills"/"sample"
    (skill/"references").mkdir(parents=True)
    (skill/"SKILL.md").write_text("# hello")
    (skill/"references"/"ref.md").write_text("approved reference")
    (skill/"private.md").write_text("not selected")
    names=[i["kind"] for i in Sources(env.work).list()]
    assert names.count("skill")==names.count("reference")==1 and len(names)==6
    assert "someverylongprivatevalue" not in redact("api_key=someverylongprivatevalue")


def test_snapshot_at_message_time(client,env):
    src=next(x for x in client.get("/api/state").json()["sources"] if x["kind"]=="note")
    old=post(client,"general","first","note",sources=[src["id"]]).json()
    (env.work/"context/notes/alpha.md").write_text("new")
    assert client.get("/api/sources/"+src["id"]).json()["text"]=="new"
    snap=client.get("/api/sources/"+src["id"]+"?message="+old["messageId"]).json()
    assert "zebra" in snap["text"]


def test_latest_lane():
    txt=P.build_prompt([], [{"title":"Test","kind":"lane","text":"old content"*5000+"newest entry"}],"claude")
    assert "newest entry" in txt and len(txt)<=P.MAX_CONTEXT
