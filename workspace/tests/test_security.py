import uuid

import pytest
from conftest import BASE, make_app, make_cfg, post
from starlette.testclient import TestClient

import server

TS_ORIGIN = "https://vesper.example.com"
TS_USER = "owner@example.com"


def test_non_loopback_client_rejected(env, fakes):
    cfg = make_cfg(env, loopback_clients=server.Config().loopback_clients)  # real default
    with TestClient(server.create_app(cfg, providers=fakes, devices=list), base_url=BASE) as c:
        r = c.get("/api/state")  # TestClient's client host is "testclient"
    assert r.status_code == 403 and "loopback" in r.json()["error"]


@pytest.mark.parametrize("headers,code", [
    ({"Host": "evil.example"}, 403),
    ({"Host": "127.0.0.1.evil.example"}, 403),
    ({"Host": "bad host!"}, 400),
    ({"X-Forwarded-For": "127.0.0.1"}, 400),
    ({"Forwarded": "for=192.0.2.3"}, 400),
    ({"X-Forwarded-Host": "localhost"}, 400),
    ({"Tailscale-User-Login": TS_USER}, 403),
])
def test_local_mode_rejects_spoofing(client, headers, code):
    r = client.get("/api/state", headers=headers)
    assert r.status_code == code and "error" in r.json()


def test_loopback_hosts_accepted(client):
    for host in ("localhost:8765", "127.0.0.1", "[::1]:8765"):
        assert client.get("/api/state", headers={"Host": host}).status_code == 200


def test_writes_need_same_origin_and_json(client):
    body = {"name": "x"}
    assert client.post("/api/rooms", json=body, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/rooms", json=body, headers={"Origin": "http://localhost:8765"}).status_code == 403
    assert client.post("/api/rooms", json=body, headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/rooms", json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    r = client.post("/api/rooms", content=b'{"name":"x"}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 415
    assert client.post("/api/rooms", json=body).status_code == 201


def test_write_without_origin_rejected(env, fakes):
    with TestClient(make_app(env, fakes), base_url=BASE) as c:
        assert c.post("/api/rooms", json={"name": "x"}).status_code == 403


def test_security_headers_and_no_cors(client):
    r = client.get("/api/state", headers={"Origin": "http://evil.example"})
    assert r.headers["cache-control"] == "no-store"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert not any(h.lower().startswith("access-control-") for h in r.headers)
    r = client.options("/api/state", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert r.status_code in (403, 415) and "access-control-allow-origin" not in r.headers
    err = client.get("/api/state", headers={"Host": "evil.example"})
    assert err.headers["cache-control"] == "no-store" and "content-security-policy" in err.headers


def test_static_allowlist(client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert client.get("/app.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/manifest.webmanifest").headers["content-type"] == "application/manifest+json"
    assert client.get("/sw.js").status_code == 200
    assert client.get("/icon-512.png").status_code == 404  # allowlisted but absent
    for p in ["/server.py", "/web/index.html", "/runtime/vesper.db", "/%2e%2e/server.py", "/..%2fserver.py",
              "/API.md", "/index.html/", "/style.css%00.js", "/.env"]:
        r = client.get(p)
        assert r.status_code == 404, p
        assert "error" in r.json()


def test_websocket_refused(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/api/state"):
            pass


# --- tailscale mode ---------------------------------------------------------
def test_tailscale_mode_requires_explicit_config(env, fakes):
    for kw in [dict(mode="tailscale"), dict(mode="tailscale", tailscale_user=TS_USER),
               dict(mode="tailscale", tailscale_user=TS_USER, origin="http://vesper.ts.net"),
               dict(mode="tailscale", tailscale_user=TS_USER, origin=TS_ORIGIN + "/app"),
               dict(mode="public")]:
        with pytest.raises(ValueError):
            server.create_app(make_cfg(env, **kw), providers=fakes, devices=list)


def test_config_from_env_defaults_local():
    c = server.Config.from_env({})
    assert c.mode == "local" and not c.gemini_verified
    assert server.Config.from_env({"VESPER_GEMINI_SUBSCRIPTION": "1"}).gemini_verified is False
    assert server.Config.from_env({"VESPER_GEMINI_SUBSCRIPTION": "verified"}).gemini_verified is True


@pytest.fixture
def ts(env, fakes):
    app = make_app(env, fakes, mode="tailscale", tailscale_user=TS_USER, origin=TS_ORIGIN)
    with TestClient(app, base_url=TS_ORIGIN) as c:
        yield c


def test_tailscale_identity_enforced(ts):
    assert ts.get("/api/state").status_code == 403
    assert ts.get("/api/state", headers={"Tailscale-User-Login": "intruder@example.com"}).status_code == 403
    assert ts.get("/api/state", headers={"Tailscale-User-Login": TS_USER.upper()}).status_code == 403
    r = ts.get("/api/state", headers={"Tailscale-User-Login": TS_USER})
    assert r.status_code == 200 and r.json()["mode"] == "tailscale"
    bad_host = ts.get("/api/state", headers={"Tailscale-User-Login": TS_USER, "Host": "evil.example"})
    assert bad_host.status_code == 403


def test_tailscale_writes_need_exact_https_origin(ts):
    h = {"Tailscale-User-Login": TS_USER}
    body = {"text": "hi", "agent": "note", "requestId": str(uuid.uuid4())}
    assert ts.post("/api/rooms/general/messages", json=body, headers=h | {"Origin": "http://vesper.example.com"}).status_code == 403
    assert ts.post("/api/rooms/general/messages", json=body, headers=h | {"Origin": "http://127.0.0.1:8765"}).status_code == 403
    assert ts.post("/api/rooms/general/messages", json=body, headers=h | {"Origin": TS_ORIGIN}).status_code == 202
