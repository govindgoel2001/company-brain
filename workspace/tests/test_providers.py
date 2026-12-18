import asyncio
import json

import pytest

import providers as P

CODEX_LOGIN = (0, "", "Logged in using ChatGPT")
CLAUDE_LOGIN = (0, json.dumps({"loggedIn": True, "authMethod":"claude.ai","subscriptionType":"pro"}), "")


class Rec:
    """Fake CLI runner: records calls, returns queued (rc, stdout, stderr) or raises."""

    def __init__(self, *results):
        self.calls, self.results = [], list(results)

    def __call__(self, argv, input, timeout, cwd):
        self.calls.append({"argv": argv, "input": input, "timeout": timeout, "cwd": cwd})
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_clean_env_strips_keys():
    env = P.clean_env({"PATH": "/bin", "HOME": "/h", "OPENAI_API_KEY": "x", "ANTHROPIC_API_KEY": "x",
                       "CLAUDE_CODE_OAUTH_TOKEN": "x", "GEMINI_API_KEY": "x", "GOOGLE_APPLICATION_CREDENTIALS": "x",
                       "XAI_API_KEY": "x", "AWS_PROFILE": "x", "CLAUDE_CODE_USE_BEDROCK": "1",
                       "GITHUB_TOKEN": "x", "VESPER_TAILSCALE_USER": "x", "CODEX_HOME": "/h/.codex"})
    assert set(env) == {"PATH", "HOME", "CODEX_HOME", "NO_COLOR"}


def test_run_cli_missing_binary():
    with pytest.raises(P.ProviderError, match="not installed"):
        P.run_cli(["vesper-definitely-missing-cli"], "", 1)


def test_codex_login_states():
    assert P.Codex(runner=Rec((0, "", "Logged in using ChatGPT\n"))).check()[0] is True
    ok, why = P.Codex(runner=Rec((0, "Logged in using an API key - sk-…", ""))).check()
    assert not ok and "API key" in why
    assert P.Codex(runner=Rec((1, "", "Not logged in"))).check()[0] is False
    ok, why = asyncio.run(P.Codex(runner=Rec(P.ProviderError("codex CLI is not installed on this machine"))).status())
    assert not ok and "not installed" in why


def _ev(**kw):
    return json.dumps(kw)


def test_codex_run_argv_stdin_and_parse():
    out = "\n".join([_ev(type="thread.started"), _ev(type="item.completed", item={"type": "reasoning", "text": "hm"}),
                     _ev(type="item.completed", item={"type": "agent_message", "text": "hello"}),
                     _ev(type="turn.completed", usage={"input_tokens":60,"cached_input_tokens":30,"output_tokens":10})])
    rec = Rec(CODEX_LOGIN, (0, out, "progress"))
    reply = P.Codex(runner=rec, cwd="/sandbox").run("PROMPT")
    assert reply == "hello" and reply.counts == (60, 10, 30)
    assert rec.calls[0]["argv"] == ["codex", "login", "status"]
    c = rec.calls[1]
    assert c["argv"] == ["codex", "exec", "--ignore-user-config", "--ephemeral", "-s", "read-only",
                         "--skip-git-repo-check", "-c", "features.shell_tool=false", "-c", 'web_search="disabled"', "--json", "-"]
    assert c["input"] == "PROMPT" and c["cwd"] == "/sandbox" and c["timeout"] == P.RUN_TIMEOUT


@pytest.mark.parametrize("out,match", [
    (_ev(type="item.started", item={"type": "command_execution", "command": "ls"}), "tool use"),
    (_ev(type="item.completed", item={"type": "mcp_tool_call"}), "tool use"),
    (_ev(type="turn.failed", error={"message": "usage limit reached"}), "usage limit"),
    ("plain text not json", "no recognizable"),
    (_ev(type="turn.completed"), "empty reply"),
])
def test_codex_guard_and_errors(out, match):
    with pytest.raises(P.ProviderError, match=match):
        P.Codex(runner=Rec(CODEX_LOGIN, (0, out, ""))).run("p")
    with pytest.raises(P.ProviderError, match="exit code 2") as exc:
        P.Codex(runner=Rec(CODEX_LOGIN, (2, "", "boom"))).run("p")
    assert "boom" not in str(exc.value)


def test_claude_status_variants():
    ok = lambda d: P.Claude(runner=Rec((0, json.dumps(d), ""))).check()  # noqa: E731
    assert ok({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "max"})[0]
    assert ok({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"})[0]
    assert not ok({"loggedIn": False, "authMethod": "claude.ai", "subscriptionType": "pro"})[0]
    assert not ok({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "free"})[0]
    assert not ok({"loggedIn": True, "authMethod": "api_key", "subscriptionType": "pro"})[0]
    assert not P.Claude(runner=Rec((1, "not logged in", ""))).check()[0]
    assert not P.Claude(runner=Rec((0, "[]", ""))).check()[0]


def test_claude_run():
    rec = Rec(CLAUDE_LOGIN, (0, json.dumps({"result":"  answer \n", "usage":{
        "input_tokens":10,"cache_read_input_tokens":20,"cache_creation_input_tokens":5,"output_tokens":4}}), ""))
    answer = P.Claude(runner=rec).run("Q")
    assert answer == "answer" and answer.counts == (35, 4, 20)
    assert rec.calls[0]["argv"] == ["claude", "auth", "status", "--json"]
    assert rec.calls[1]["argv"] == ["claude", "-p", "--restricted", "--strict-mcp-config", "--tools", "",
                                    "--no-session-persistence", "--output-format", "json"]
    assert rec.calls[1]["input"] == "Q"
    with pytest.raises(P.ProviderError, match="empty reply"):
        P.Claude(runner=Rec(CLAUDE_LOGIN, (0, "  ", ""))).run("Q")


@pytest.mark.parametrize("provider,login", [(P.Claude, CLAUDE_LOGIN), (P.Codex, CODEX_LOGIN)])
def test_cached_status_never_substitutes_for_login(provider, login):
    rec = Rec(login, (1, "", "not logged in"))
    adapter = provider(runner=rec)
    assert asyncio.run(adapter.status())[0]
    with pytest.raises(P.ProviderError):
        adapter.run("keep this local")
    assert len(rec.calls) == 2 and all(call["input"] == "" for call in rec.calls)


def test_context_bounded_with_large_archive():
    message = {"role":"user", "agent":"codex", "text":"z"*20000, "created":"2026-12-17"}
    files = [{"kind":"note","title":"x"*120, "text":"a"*1300} for _ in range(500)]
    prompt = P.build_prompt([message], files, "codex")
    assert len(prompt) <= P.MAX_CONTEXT
    assert message["text"] in prompt and "omitted" in prompt


def test_gemini_disabled_unless_verified(tmp_path):
    agy, st = tmp_path / "agy", tmp_path / "s.json"
    rec = Rec()
    g = P.Gemini(str(agy), str(st), verified=False, runner=rec)
    assert not g.check()[0] and "VESPER_GEMINI_SUBSCRIPTION" in g.check()[1]
    with pytest.raises(P.ProviderError):
        g.run("x")
    assert rec.calls == []
    assert "not found" in P.Gemini(str(agy), str(st), verified=True, runner=rec).check()[1]


def test_gemini_stream_json(tmp_path):
    agy, st = tmp_path / "agy", tmp_path / "s.json"
    agy.write_bytes(b"")
    st.write_bytes(b"{}")
    out = "\n".join(["noise", _ev(event="progress"), _ev(event="result", result={"status": "SUCCESS", "response": "hi there"})])
    rec = Rec((0, out, ""))
    g = P.Gemini(str(agy), str(st), verified=True, runner=rec)
    assert g.check()[0] and g.run("PROMPT") == "hi there"
    c = rec.calls[0]
    assert c["argv"] == [str(agy), "--settings", str(st), "--input-format", "stream-json", "--output-format",
                         "stream-json", "--disable-slash-commands", "--print-timeout", "5m"]
    assert json.loads(c["input"]) == {"event": "user", "message": {"content": "PROMPT"}}
    with pytest.raises(P.ProviderError, match="QUOTA"):
        P.Gemini(str(agy), str(st), True, runner=Rec((0, _ev(event="result", result={"status": "QUOTA"}), ""))).run("p")
    with pytest.raises(P.ProviderError, match="no result"):
        P.Gemini(str(agy), str(st), True, runner=Rec((1, "", "crash"))).run("p")


def test_grok_hermes_fail_closed():
    for p in (P.Closed("grok", "Grok", P.GROK_REASON), P.Closed("hermes", "Hermes", P.HERMES_REASON)):
        ok, why = p.check()
        assert not ok and p.name in why and "handoff" in why
        with pytest.raises(P.ProviderError):
            p.run("x")


def test_default_providers_ids():
    class C: agy_path = "/nope/agy"; agy_settings = "/nope/s.json"; gemini_verified = False  # noqa: E702
    provs = P.default_providers(C(), cwd="/tmp")
    assert list(provs) == ["codex", "claude", "gemini", "grok", "hermes"]
    assert not provs["gemini"].check()[0]


def _m(role, text, agent="claude", status="done"):
    return {"role": role, "agent": agent, "text": text, "status": status, "created": "2026-01-01T00:00:00.000Z"}


def test_prompt_labels_order_and_skips_failed():
    msgs = [_m("user", "q1"), _m("assistant", "a1"), _m("note", "n1", "note"),
            _m("assistant", "Interrupted", status="error"), _m("user", "q2", "codex")]
    p = P.build_prompt(msgs, [{"id": "s", "title": "Now", "kind": "now", "text": "src body"}], "codex")
    assert p.index("src body") < p.index("q1") < p.index("Assistant (claude)") < p.index("Owner note") < p.index("q2")
    assert "Interrupted" not in p and "omitted" not in p and "Assistant (codex)" in p


def test_prompt_bounded_with_truncation_markers():
    msgs = [_m("user", f"msg{i} " + "x" * 2000) for i in range(60)]
    big = [{"id": str(i), "title": f"S{i}", "kind": "note", "text": "y" * 50_000} for i in range(3)]
    p = P.build_prompt(msgs, big, "claude", max_chars=30_000, max_source_chars=9_000)
    assert len(p) <= 30_000
    assert "earlier message(s) omitted" in p and "source truncated" in p
    assert "msg59" in p and "msg0 " not in p


def test_prompt_keeps_oversized_latest_message():
    p = P.build_prompt([_m("user", "z" * 50_000 + "END")], [], "claude", max_chars=5_000)
    assert "END" in p and "start truncated" in p and len(p) <= 5_000


def test_tailscale_devices_strip_ips_and_accounts():
    data = {"Self": {"HostName": "vps", "OS": "linux", "Online": True, "TailscaleIPs": ["192.0.2.1"], "UserID": 1},
            "Peer": {"k": {"HostName": "laptop", "OS": "windows", "Online": False, "TailscaleIPs": ["192.0.2.2"]}},
            "User": {"1": {"LoginName": "me@example.com"}}}
    devs = P.tailscale_devices(Rec((0, json.dumps(data), "")))
    assert devs == [{"name": "vps", "os": "linux", "online": True}, {"name": "laptop", "os": "windows", "online": False}]
    assert P.tailscale_devices(Rec(P.ProviderError("missing"))) == []
    assert P.tailscale_devices(Rec((1, "", "stopped"))) == []
