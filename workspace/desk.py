"""Private library, subscriptions, connection inventory and team management."""
import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.routing import Route

import connectors
import importing
import team
from sources import SOURCE_ID_RE
from store import now
from workspace import BUILTINS


def month_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
        raise HTTPException(400, "Choose a calendar month.")
    return value


def measure(value, money=False):
    if value is None or value == "":
        return None
    pattern = r"[0-9]{1,9}(?:\.[0-9]{1,2})?" if money else r"[0-9]{1,13}"
    if not re.fullmatch(pattern, str(value)):
        raise HTTPException(400, "Use positive whole token counts and USD amounts with up to two decimals.")
    if not money:
        return int(value)
    units, _, fraction = str(value).partition(".")
    return int(units)*100 + int(fraction.ljust(2,"0"))


def save_accounts(store, rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 250:
        raise HTTPException(400, "Use 1 to 250 monthly records.")
    seen = set()
    with store.tx() as db:
        for d in rows:
            if not isinstance(d, dict):
                raise HTTPException(400, "Invalid billing record.")
            service, month = team.label(d.get("service")), month_key(d.get("month"))
            if (service, month) in seen:
                raise HTTPException(400, "Use a single total for each service and month.")
            seen.add((service, month))
            plan = team.label(d["plan"]) if d.get("plan") else ""
            db.execute("INSERT OR REPLACE INTO accounts VALUES(?,?,?,?,?,?,?,?)",
                       (service, month, plan, measure(d.get("fee"), True), measure(d.get("spend"), True),
                        measure(d.get("tokens")), measure(d.get("budget"), True), measure(d.get("allowance"))))


def usage(store, month):
    # Carry forward recurring fees and budgets, never previous metered charges or usage.
    plans = store.q("""SELECT a.* FROM accounts a JOIN
        (SELECT service, MAX(month) AS latest FROM accounts WHERE month<=? GROUP BY service) b
        ON a.service=b.service AND a.month=b.latest ORDER BY a.service""", (month,))
    calls = store.q("""SELECT agent, COUNT(*) AS calls, COUNT(input+output) AS reported,
        SUM(input) AS incoming, SUM(output) AS outgoing, SUM(cached) AS cached,
        SUM(input+output) AS total FROM model_calls WHERE created>=? AND created<? GROUP BY agent""",
        (month, month + "."))
    return dict(month=month, calls=[dict(r) for r in calls], plans=[
        dict(r) if r["month"] == month else dict(r, tokens=None, spend=None) for r in plans])


def library(store, srcs):
    sources = srcs.list()
    paths = srcs._scan()
    filing = {r["sid"]: r for r in store.q("SELECT * FROM filing")}
    since = (datetime.now(timezone.utc) - timedelta(days=8)).date().isoformat()
    events = {}
    # Group within minutes so devices in half- and quarter-hour time zones agree at midnight.
    for row in store.q("""SELECT sid,action,COUNT(*) AS n,MAX(happened) AS stamp
        FROM (SELECT * FROM activity WHERE happened>=? UNION ALL
        SELECT a.source_id,'attached',a.captured FROM attachments a JOIN messages m ON m.id=a.message_id
        WHERE a.captured>=? AND m.role IN ('user','note')) GROUP BY sid,action,substr(happened,1,16)""", (since,since)):
        events.setdefault(row["sid"], []).append(dict(row))
    for s in sources:
        sid, kind = s["id"], s["kind"]
        path = paths.get(sid, (None,))[0]
        default = {"lane":"Telegram", "skill":"Skills", "reference":"Skills", "brief":"Departments",
                   "ledger":"Ledgers", "archive":"Ledgers", "handoff":"Handoffs"}.get(kind, "Company")
        if kind == "project" and path:
            default = path.parent.name
        entry = filing.get(sid)
        s.update(project=entry["project"] if entry else default, pinned=bool(entry and entry["pinned"]),
                 events=events.get(sid, []), file=path.name if isinstance(path, Path) else s["title"])
    return sources


def routes(store, srcs, cfg, body):
    current = {}
    running = asyncio.Lock()
    enabled = cfg.codex_mcp and not cfg.demo
    sharing = cfg.team and cfg.mode == "tailscale" and not cfg.demo

    async def overview(req):
        month = month_key(req.query_params.get("month", now()[:7]))
        files = await asyncio.to_thread(library, store, srcs)
        return JSONResponse(dict(files=files, demo=cfg.demo, usage=usage(store, month),
            builtins=BUILTINS, bridge=enabled, connections=current,
            configured=[] if cfg.demo or cfg.work_root else connectors.configured(Path(__file__).resolve().parents[1]),
            sharing=sharing, members=[dict(r) for r in store.q("SELECT * FROM teammates ORDER BY project,login")],
            boards=[r[0] for r in store.q("SELECT DISTINCT project FROM board ORDER BY project")]))

    async def change(req):
        d = await body(req)
        op = d.get("action")
        if op == "preview":
            return JSONResponse({"rows": importing.preview(d)})
        if op == "import":
            return JSONResponse(importing.ingest(store, d))
        if op in ("file", "forget"):
            sid = d.get("id")
            if (not isinstance(sid, str) or not SOURCE_ID_RE.fullmatch(sid)
                    or not await asyncio.to_thread(srcs.get, sid)):
                raise HTTPException(404, "Source unavailable.")
            with store.tx() as db:
                if op == "forget":
                    if not db.execute("DELETE FROM imports WHERE sid=?", (sid,)).rowcount:
                        raise HTTPException(400, "Only imported copies can be removed.")
                    db.execute("DELETE FROM filing WHERE sid=?", (sid,))
                    db.execute("DELETE FROM activity WHERE sid=?", (sid,))
                else:
                    db.execute("INSERT OR REPLACE INTO filing VALUES(?,?,?)",
                               (sid, team.label(d.get("project")), d.get("pinned") is True))
        elif op == "billing":
            save_accounts(store, d.get("rows"))
        elif op == "clear":
            with store.tx() as db:
                db.execute("DELETE FROM accounts WHERE service=? AND month=?",
                           (team.label(d.get("service")), month_key(d.get("month"))))
        elif op == "member":
            if not (sharing or cfg.demo):
                raise HTTPException(403, "Teammates require the private Tailscale team portal.")
            team.membership(store, d, cfg.tailscale_user)
        elif op in ("note", "publish", "remove", "board"):
            return JSONResponse(team.board(store, d.get("project"), None if op == "board" else d))
        else:
            raise HTTPException(400, "Unsupported action.")
        return JSONResponse({"ok": True})

    async def bridge(req):
        nonlocal current
        d = await body(req)
        if not enabled or d.get("action") not in ("inventory", "preview", "connect"):
            raise HTTPException(403, "Enable the host connector to use Composio.")
        if running.locked():
            raise HTTPException(409, "Another connection check is running.")
        async with running:
            result = await asyncio.to_thread(connectors.connect, d)
            if d["action"] == "inventory":
                current = result
        return JSONResponse(result)

    return [Route("/api/desk", overview), Route("/api/desk", change, methods=["POST"]),
            Route("/api/connectors", bridge, methods=["POST"])]
