"""Vesper backend.

Run:  uvicorn server:app --host 127.0.0.1 --port 8765 --no-proxy-headers
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

import providers as P
import workspace as W
import desk
import team
from catalog import Catalog
from sources import SOURCE_ID_RE, Sources
from store import Busy, Conflict, NotFound, Store

ROOT = Path(__file__).resolve().parent
AGENT_IDS = ("note", "codex", "claude", "gemini", "grok", "hermes")
ROOM_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
MAX_BODY, MAX_TEXT, MAX_NAME, MAX_SOURCES = 256_000, 20_000, 80, 3

STATIC = {
    "/desk.js": ("desk.js", "text/javascript"), "/desk.css": ("desk.css", "text/css"),
    "/fresco.webp": ("fresco.webp", "image/webp"),
    "/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"), "/app.js": ("app.js", "text/javascript"),
    "/art.webp": ("art.webp", "image/webp"), "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon-192.png": ("icon-192.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript"),
}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
HOST_RE = re.compile(r"(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::\d{1,5})?")
PROXY_HEADERS = {"forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-forwarded-port",
                 "x-forwarded-server", "x-real-ip", "x-original-forwarded-for", "true-client-ip", "cf-connecting-ip"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
       "connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'self'")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY", "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@dataclass
class Config:
    mode: str = "local"
    tailscale_user: str = ""
    origin: str = ""
    data_dir: Path = ROOT / "runtime"
    web_dir: Path = ROOT / "web"
    work_root: str = ""
    loopback_clients: frozenset = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})
    gemini_verified: bool = False
    agy_path: str = ""
    agy_settings: str = ""
    max_concurrent_turns: int = 2
    display_name: str = "Vesper"
    demo: bool = False
    grok_verified: bool = False
    hermes_context: str = ""
    codex_mcp: bool = False
    team: bool = False

    @classmethod
    def from_env(cls, env=os.environ) -> "Config":
        c = cls()
        c.mode = env.get("VESPER_MODE", "local").strip().lower()
        c.tailscale_user = env.get("VESPER_TAILSCALE_USER", "").strip()
        c.origin = env.get("VESPER_ORIGIN", "").strip()
        c.display_name = env.get("VESPER_DISPLAY_NAME", "Vesper").strip()[:24] or "Vesper"
        c.demo = env.get("VESPER_DEMO") == "1"
        c.codex_mcp = env.get("VESPER_CODEX_MCP") == "1"
        c.team = env.get("VESPER_TEAM") == "1"
        c.grok_verified = env.get("VESPER_GROK_SUBSCRIPTION") == "verified"
        c.hermes_context = env.get("VESPER_HERMES_CONTEXT", "").strip()
        if env.get("VESPER_DATA_DIR"):
            c.data_dir = Path(env["VESPER_DATA_DIR"])
        c.work_root = env.get("VESPER_WORK_ROOT", "").strip()
        c.gemini_verified = env.get("VESPER_GEMINI_SUBSCRIPTION", "") == "verified"
        c.agy_path = env.get("VESPER_AGY_PATH", c.agy_path)
        c.agy_settings = env.get("VESPER_AGY_SETTINGS", c.agy_settings)
        return c

    def validate(self) -> None:
        if self.mode not in ("local", "tailscale"):
            raise ValueError("VESPER_MODE must be 'local' or 'tailscale'")
        if self.mode == "tailscale":
            u = urlsplit(self.origin)
            if not self.tailscale_user:
                raise ValueError("tailscale mode requires VESPER_TAILSCALE_USER")
            if u.scheme != "https" or not u.hostname or u.path or u.query or u.fragment or u.username:
                raise ValueError("tailscale mode requires VESPER_ORIGIN=https://<host>[:port] (no path)")


class Guard:
    """Outermost ASGI layer: client/Host/identity/Origin checks + security headers."""

    def __init__(self, app, cfg: Config):
        self.app, self.cfg = app, cfg
        self.portal = None

    def check(self, scope) -> tuple[int, str] | None:
        cfg, hdrs = self.cfg, {}
        for k, v in scope.get("headers", []):
            k = k.decode("latin-1").lower()
            if k in hdrs and k in ("host", "origin", "tailscale-user-login", "content-type"):
                return 400, "duplicate header"
            hdrs[k] = v.decode("latin-1")
        peer = (scope.get("client") or ("",))[0]
        if peer not in cfg.loopback_clients:
            return 403, "only loopback clients are accepted"
        host = hdrs.get("host", "").lower()
        m = HOST_RE.fullmatch(host)
        if not m:
            return 400, "invalid Host header"
        if cfg.mode == "local":
            if PROXY_HEADERS & hdrs.keys():
                return 400, "proxy headers are not accepted"
            if any(h.startswith("tailscale-") for h in hdrs):
                return 403, "Tailscale identity headers are not accepted in local mode"
            if m.group(1) not in LOOPBACK_HOSTS:
                return 403, "Host must be a loopback address"
            origin = f"http://{host}"
        else:  # tailscale serve -> loopback; forwarded headers are ignored, never trusted
            if hdrs.get("tailscale-user-login") != cfg.tailscale_user:
                return 403, "Tailscale user is not authorized"
            if host != urlsplit(cfg.origin).netloc.lower() and m.group(1) not in LOOPBACK_HOSTS:
                return 403, "Host does not match the configured origin"
            origin = cfg.origin
        if scope["method"] not in ("GET", "HEAD"):
            if hdrs.get("origin") != origin:
                return 403, "write rejected: Origin missing or not same-origin"
            if hdrs.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
                return 403, "write rejected: cross-site request"
            if hdrs.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                return 415, "Content-Type must be application/json"
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        if self.portal and scope["path"] in ("/team", "/team.js", "/team.css", "/api/board"):
            return await self.portal(scope, receive, send)
        api = scope["path"].startswith("/api/")

        async def send_secure(msg):
            if msg["type"] == "http.response.start":
                h = MutableHeaders(scope=msg)
                for k, v in SECURITY_HEADERS.items():
                    h[k] = v
                if api:
                    h["Cache-Control"] = "no-store"
            await send(msg)

        err = self.check(scope)
        if err:
            return await JSONResponse({"error": err[1]}, status_code=err[0])(scope, receive, send_secure)
        await self.app(scope, receive, send_secure)


def _err(status: int, msg: str):
    raise HTTPException(status, msg)


async def _json_body(req: Request) -> dict:
    cl = req.headers.get("content-length")
    if cl and (not cl.isdigit() or int(cl) > MAX_BODY):
        _err(413, "request body too large")
    raw = b""
    async for chunk in req.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            _err(413, "request body too large")
    try:
        data = json.loads(raw)
    except ValueError:
        _err(400, "invalid JSON")
    if not isinstance(data, dict):
        _err(400, "JSON object expected")
    return data


def _room_id(req: Request) -> str:
    rid = req.path_params["id"]
    if not ROOM_ID_RE.fullmatch(rid):
        _err(404, "room not found")
    return rid


def create_app(cfg: Config | None = None, providers: dict | None = None, devices=None, sources=None) -> Guard:
    cfg = cfg or Config.from_env()
    cfg.validate()
    data_dir = Path(cfg.data_dir)
    sandbox = data_dir / "sandbox"
    sandbox.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "vesper.db")
    provs = providers if providers is not None else P.default_providers(cfg, cwd=str(sandbox))
    catalog = Catalog(cfg.work_root or ROOT / "data", ROOT.parent if not cfg.work_root else None, store)
    apps = catalog.apps
    srcs = sources or catalog
    devices_fn = devices or P.tailscale_devices
    if cfg.demo:
        devices_fn = lambda: []
        provs = {k:P.Closed(k,p.name,"Demo mode. Use Note or open a configured workspace.")
                 for k,p in provs.items()}
    tasks: set[asyncio.Task] = set()
    rt = {"sem": None, "dev_t": -1e9, "dev": []}

    async def get_devices():
        if time.monotonic() - rt["dev_t"] > 30:
            try:
                rt["dev"] = list(await asyncio.to_thread(devices_fn))
            except Exception:
                rt["dev"] = []
            rt["dev_t"] = time.monotonic()
        return rt["dev"]

    async def run_turn(room_id: str, reply_id: str, agent: str, options: dict):
        try:
            prov = provs.get(agent)
            if prov is None:
                raise P.ProviderError(f"agent '{agent}' is not configured")
            ok, detail = await prov.status()
            if not ok:
                raise P.ProviderError(f"{prov.name} unavailable: {detail}")
            history, atts = await asyncio.to_thread(store.context, room_id, reply_id)
            rt["sem"] = rt["sem"] or asyncio.Semaphore(cfg.max_concurrent_turns)
            async with rt["sem"]:
                text = await W.assisted(prov, history, atts, agent, options, srcs, store,
                                        room_id, reply_id, get_devices, apps)
            store.finish(reply_id, "done", text)
        except P.ProviderError as e:
            store.finish(reply_id, "error", str(e) or "model call failed")
        except asyncio.CancelledError:
            raise
        except Exception:
            store.finish(reply_id, "error", "Internal error while running the model; your message is saved.")

    refreshing=set()
    async def ui_status(p):
        if providers is not None:
            return await p.status()
        if p not in refreshing and (not p._cached or time.monotonic()-p._cached[0] >= p.status_ttl):
            refreshing.add(p)
            task=asyncio.create_task(p.status())
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            task.add_done_callback(lambda _:refreshing.discard(p))
        if p._cached and time.monotonic()-p._cached[0] < 300:
            return p._cached[1]
        return False,"Checking subscription…"

    async def state(req: Request):
        statuses = await asyncio.gather(*(ui_status(p) for p in provs.values()))
        agents = [{"id": "note", "name": "Note", "available": True,
                   "detail": "Saves a note in this room (no AI)"}]
        agents += [{"id": k, "name": p.name, "available": bool(s[0]), "detail": str(s[1])}
                   for (k, p), s in zip(provs.items(), statuses)]
        return JSONResponse({"rooms": store.list_rooms(), "agents": agents, "devices": await get_devices(),
                             "sources": await asyncio.to_thread(srcs.list), "mode": cfg.mode,
                             "apps":apps.labels(), "address":cfg.origin, "displayName":cfg.display_name})

    async def get_room(req: Request):
        try:
            return JSONResponse(store.get_room(_room_id(req)))
        except NotFound as e:
            _err(404, str(e))

    async def create_room(req: Request):
        name = (await _json_body(req)).get("name")
        if not isinstance(name, str) or not (name := name.strip()) or len(name) > MAX_NAME or CTRL_RE.search(name):
            _err(400, f"name must be 1-{MAX_NAME} characters without control characters")
        return JSONResponse({"id": store.create_room(name)}, status_code=201)

    async def post_message(req: Request):
        rid = _room_id(req)
        d = await _json_body(req)
        text, agent, req_id, src_ids = d.get("text"), d.get("agent"), d.get("requestId"), d.get("sources")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\x00" in text:
            _err(400, f"text must be 1-{MAX_TEXT} characters")
        if agent not in AGENT_IDS:
            _err(400, "unknown agent")
        options = d.get("options", {})
        if (not isinstance(options,dict) or set(options)-{"app","recall","tools"} or
                not all(isinstance(options.get(k,False),bool) for k in ("recall","tools")) or
                ("app" in options and (not isinstance(options["app"],str) or options["app"] not in apps.labels()))):
            _err(400, "unknown workspace option")
        try:
            req_id = str(uuid.UUID(req_id)) if isinstance(req_id, str) else ""
        except ValueError:
            req_id = ""
        if not req_id:
            _err(400, "requestId must be a UUID")
        src_ids = [] if src_ids is None else src_ids
        if (not isinstance(src_ids, list) or len(src_ids) > MAX_SOURCES
                or not all(isinstance(s, str) and SOURCE_ID_RE.fullmatch(s) for s in src_ids)):
            _err(400, f"sources must be a list of at most {MAX_SOURCES} source ids")
        snaps = []
        if not store.has_request(req_id):
            for sid in dict.fromkeys(src_ids):
                s = await asyncio.to_thread(srcs.get, sid)
                if not s:
                    _err(400, "unknown source")
                snaps.append(s)
        try:
            res = store.submit(rid, req_id, text, agent, snaps)
        except NotFound as e:
            _err(404, str(e))
        except (Busy, Conflict) as e:
            _err(409, str(e))
        if res["replyId"] and not res["duplicate"]:
            t = asyncio.create_task(run_turn(rid, res["replyId"], agent, options))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
        return JSONResponse(res, status_code=200 if res["duplicate"] else 202)

    async def get_source(req: Request):
        sid = req.path_params["id"]
        if not SOURCE_ID_RE.fullmatch(sid):
            _err(404, "source not found")
        mid = req.query_params.get("message")
        if mid:
            s = store.snapshot(sid, mid)
        else:
            s = await asyncio.to_thread(srcs.get, sid)
            if s:
                store.track(sid, "opened")
            s = {"title": s["title"], "text": s["text"], "kind": s["kind"]} if s else store.snapshot(sid)
        if not s:
            _err(404, "source not found")
        return JSONResponse(s)

    async def tool(req):
        d = await _json_body(req)
        name,q = d.get("name"), d.get("query","")
        if not isinstance(name,str) or name not in apps.labels() or not isinstance(q,str) or len(q)>160:
            _err(400, "Invalid app or query")
        try:
            return JSONResponse({"text":await asyncio.to_thread(apps,name,q)})
        except P.ProviderError as e:
            _err(503,str(e))

    async def search(req: Request):
        q = req.query_params.get("q", "").strip()
        if not 1 <= len(q) <= 200:
            _err(400, "q must be 1-200 characters")
        hits = store.search(q) + await asyncio.to_thread(srcs.search, q)
        return JSONResponse({"hits": hits})

    async def static(req: Request):
        name, ctype = STATIC[req.url.path]
        p = Path(cfg.web_dir) / name
        if not p.is_file():
            _err(404, "not found")
        return Response(p.read_bytes(), media_type=ctype, headers={"Cache-Control": "no-cache"})

    async def http_error(req, exc: HTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else "error"
        return JSONResponse({"error": detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    async def server_error(req, exc):
        return JSONResponse({"error": "internal server error"}, status_code=500)

    @asynccontextmanager
    async def lifespan(app):
        store.recover_interrupted()
        if providers is None:
            await asyncio.gather(*(ui_status(p) for p in provs.values()))
        yield
        for t in list(tasks):
            t.cancel()
        store.recover_interrupted()

    routes = [
        *desk.routes(store, srcs, cfg, _json_body),
        Route("/api/tool",tool,methods=["POST"]),
        Route("/api/state", state, methods=["GET"]),
        Route("/api/rooms", create_room, methods=["POST"]),
        Route("/api/rooms/{id}", get_room, methods=["GET"]),
        Route("/api/rooms/{id}/messages", post_message, methods=["POST"]),
        Route("/api/sources/{id}", get_source, methods=["GET"]),
        Route("/api/search", search, methods=["GET"]),
        *[Route(path, static, methods=["GET"]) for path in STATIC],
    ]
    app = Starlette(routes=routes, lifespan=lifespan,
                    exception_handlers={HTTPException: http_error, Exception: server_error})
    app.router.redirect_slashes = False  # exact paths only
    guard = Guard(app, cfg)
    if cfg.team and cfg.mode == "tailscale" and not cfg.demo:
        guard.portal = team.portal(cfg, store, Guard, _json_body, app.exception_handlers)
    guard.store, guard.tasks = store, tasks  # for tests/inspection
    return guard


def __getattr__(name):  # lazy `server:app` so importing for tests has no side effects
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="127.0.0.1", port=8765, proxy_headers=False)
