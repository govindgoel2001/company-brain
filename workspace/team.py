"""A small, separate Tailscale-only portal. No room, file or model routes."""
import re
from dataclasses import replace

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from sources import redact
from store import now


def label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w][\w .()+&/-]{0,59}", value.strip()):
        raise HTTPException(400, "Enter a name of 1–60 characters, starting with a letter or number.")
    return value.strip()


def membership(store, data, owner):
    login, project, role = data.get("login"), label(data.get("project")), data.get("role")
    if (not isinstance(login, str) or not re.fullmatch(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]+", login, flags=re.ASCII)
            or len(login) > 254 or login.casefold() == owner.casefold()
            or role not in ("reader", "contributor", "remove")):
        raise HTTPException(400, "Use a teammate’s exact Tailscale email and a valid role.")
    with store.tx() as db:
        if role == "remove":
            db.execute("DELETE FROM teammates WHERE project=? AND login=?", (project, login))
        else:
            db.execute("INSERT OR REPLACE INTO teammates VALUES(?,?,?)", (project, login, role))


def board(store, project, data=None, guest=None):
    """Recheck access in the same transaction as every read and write."""
    project = label(project)
    with store.tx() as db:
        role = "owner"
        if guest is not None:
            row = db.execute("SELECT role FROM teammates WHERE login=? AND project=?", (guest, project)).fetchone()
            if not row:
                raise HTTPException(403, "No access to this project.")
            role = row[0]
        if data is not None:
            op = data.get("action")
            if op == "remove" and role == "owner" and type(data.get("id")) is int:
                db.execute("DELETE FROM board WHERE project=? AND id=?", (project, data["id"]))
            elif (op == "note" and role in ("owner", "contributor")) or (op == "publish" and role == "owner"):
                body, title = data.get("body"), data.get("title") if op == "publish" else ""
                if (not isinstance(body, str) or not body.strip() or len(body) > (40000 if title else 4000)
                        or not isinstance(title, str) or len(title) > 120 or "\x00" in body):
                    raise HTTPException(400, "Use up to 4,000 characters for notes or 40,000 for a named excerpt.")
                db.execute("INSERT INTO board(project,author,title,body,created) VALUES(?,?,?,?,?)",
                           (project, guest or "Owner", redact(title), redact(body.strip()), now()))
            else:
                raise HTTPException(403, "This action is unavailable for this role.")
        items = [dict(row) for row in db.execute(
            "SELECT * FROM board WHERE project=? ORDER BY id DESC LIMIT 100", (project,))]
    return {"items": items, "role": role}


def portal(cfg, store, guard, json_body, handlers):
    async def page(req):
        name, mime = {"/team": ("team.html", "text/html"), "/team.js": ("team.js", "text/javascript"),
                      "/team.css": ("team.css", "text/css")}[req.url.path]
        source = cfg.web_dir / name
        if not source.is_file():
            raise HTTPException(404, "Board asset unavailable.")
        return Response(source.read_bytes(), media_type=mime, headers={"Cache-Control": "no-store"})

    async def shared(req):
        user = req.headers["tailscale-user-login"]
        projects = [r[0] for r in store.q("SELECT project FROM teammates WHERE login=? ORDER BY project", (user,))]
        if not projects:
            raise HTTPException(403, "Access revoked.")
        data = await json_body(req) if req.method == "POST" else None
        project = data.get("project") if data is not None else req.query_params.get("project", projects[0])
        return JSONResponse(dict(projects=projects, project=project, **board(store, project, data, guest=user)))

    site = Starlette(routes=[Route("/team", page), Route("/team.js", page), Route("/team.css", page),
                             Route("/api/board", shared, methods=["GET", "POST"])], exception_handlers=handlers)
    site.router.redirect_slashes = False

    async def dispatch(scope, receive, send):
        login = next((v.decode("latin1") for k,v in scope["headers"] if k.lower() == b"tailscale-user-login"), "")
        if not login or not store.q("SELECT 1 FROM teammates WHERE login=? LIMIT 1", (login,)):
            return await JSONResponse({"error": "No team access."}, 403,
                                      headers={"Cache-Control": "no-store"})(scope, receive, send)
        # Only this four-route subapp can authorize a member. Reuse all transport and origin checks.
        await guard(site, replace(cfg, tailscale_user=login))(scope, receive, send)

    return dispatch
