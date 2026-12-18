"""Opt-in host MCP discovery and fixed Composio reads. No model turn or generic RPC endpoint."""
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from starlette.exceptions import HTTPException

from importing import document, plain
from sources import redact
from store import now

SERVICES = ("outlook", "gmail", "googledrive", "github", "notion", "slack")
READS = {
    "outlook": ("OUTLOOK_LIST_MESSAGES", {"folder": "inbox", "top": 5,
                "select": ["subject", "from", "receivedDateTime", "body"], "orderby": ["receivedDateTime desc"]}),
    "gmail": ("GMAIL_FETCH_EMAILS", {"label_ids": ["INBOX"], "max_results": 10,
               "include_payload": False, "verbose": False}),
    "googledrive": ("GOOGLEDRIVE_FIND_FILE", {"q": "trashed = false", "orderBy": "modifiedTime desc",
                    "pageSize": 15, "fields": "files(name,webViewLink,modifiedTime)"}),
}
IDENT = re.compile(r"[a-zA-Z0-9_.-]{1,128}")


def configured(root):
    try:
        obj = json.loads((Path(root)/".mcp.json").read_text(encoding="utf-8"))
        return sorted(k for k in obj["mcpServers"] if IDENT.fullmatch(k) and redact(k) == k)
    except (OSError, ValueError, TypeError, KeyError):
        return []


class Host:
    def __enter__(self):
        exe = shutil.which("codex.exe" if os.name == "nt" else "codex")
        if not exe:
            raise HTTPException(503, "Install Codex CLI on the workspace host first.")
        self.proc = subprocess.Popen([exe, "app-server", "--stdio"], cwd=Path.home(),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.inbox, self.seq = queue.Queue(), 0
        threading.Thread(target=self._listen, daemon=True).start()
        try:
            self.rpc("initialize", {"clientInfo": {"name": "vesper", "title": "Vesper", "version": "1.0"},
                                    "capabilities": {"experimentalApi": True}})
            self._send({"method": "initialized", "params": {}})
            return self
        except Exception:
            self.__exit__()
            raise

    def _listen(self):
        for line in self.proc.stdout:
            try:
                self.inbox.put(json.loads(line))
            except ValueError:
                continue
        self.inbox.put(None)

    def _send(self, data):
        self.proc.stdin.write(json.dumps(data).encode() + b"\n")
        self.proc.stdin.flush()

    def rpc(self, method, params):
        self.seq += 1
        self._send({"method": method, "params": params, "id": self.seq})
        until = time.monotonic() + 65
        while time.monotonic() < until:
            msg = self.inbox.get(timeout=max(.1, until-time.monotonic()))
            if msg is None or ("method" in msg and "id" in msg):
                raise ValueError()
            if msg.get("id") == self.seq:
                return msg["result"]
        raise TimeoutError()

    def __exit__(self, *args):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()

    def inventory(self):
        servers, cursor = [], None
        for _ in range(10):
            page = self.rpc("mcpServerStatus/list", {"detail": "toolsAndAuthOnly", "limit": 100, "cursor": cursor})
            servers.extend(page["data"])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return clean_servers(servers)

    def call(self, name, args):
        if not hasattr(self, "thread"):
            self.thread = self.rpc("thread/start", {"ephemeral": True, "cwd": str(Path.home())})["thread"]["id"]
        obj = self.rpc("mcpServer/tool/call", {"server": "composio", "threadId": self.thread,
                                              "tool": "COMPOSIO_" + name, "arguments": args})
        if obj.get("isError"):
            raise ValueError()
        payload = obj.get("structuredContent") or json.loads(obj["content"][0]["text"])
        if payload.get("successful") is False or payload.get("error"):
            raise ValueError()
        return payload.get("data", payload)


def clean_servers(servers):
    rows = []
    for s in servers:
        if not IDENT.fullmatch(s["name"]) or redact(s["name"]) != s["name"]:
            continue
        tools = sorted(t for t in s.get("tools", {}) if isinstance(t, str) and IDENT.fullmatch(t) and redact(t) == t)
        auth = s.get("authStatus", "unknown")
        rows.append(dict(name=s["name"], tools=tools, auth=auth if IDENT.fullmatch(auth) else "unknown"))
    return rows


def accounts(host, session):
    results = host.call("MANAGE_CONNECTIONS", {"session_id": session,
                        "toolkits": [dict(name=k, action="list") for k in SERVICES]})["results"]
    return {k: [a for a in results[k].get("accounts", []) if str(a.get("status")).lower() == "active"]
            for k in SERVICES if k in results}


def account_label(account, i):
    alias = str(account.get("alias") or "Account " + str(i+1))
    return redact(alias[:60]) + (" · default" if account.get("is_default") else "") + " · " + account["id"][-5:]


def parse_rows(service, data):
    rows = []
    if service == "outlook":
        for m in data["value"][:5]:
            sender = (m.get("from") or {}).get("emailAddress", {}).get("address", "")
            body = m.get("body") or {}
            content = body.get("content", "")
            if str(body.get("contentType")).lower() == "html":
                content = plain(content)
            rows.append(document(m.get("subject") or "Outlook message",
                                 f"From {sender}\n{m.get('receivedDateTime','')}\n\n{content}"))
    if service == "gmail":
        for m in data["messages"][:10]:
            rows.append(document(m.get("subject") or "Gmail message",
                                 f"From {m.get('sender','')}\n{m.get('messageTimestamp','')}\n{m.get('snippet','')}"))
    if service == "googledrive":
        for f in data["files"][:15]:
            rows.append(document(f["name"], f"Drive · {f.get('modifiedTime','')}\n{f.get('webViewLink','')}"))
    return rows


def connect(data):
    op, service = data.get("action"), data.get("service")
    if op != "inventory" and service not in tuple(READS):
        raise HTTPException(400, "Unsupported source.")
    try:
        with Host() as host:
            servers = host.inventory()
            result = dict(servers=servers, checked=now(), accounts={})
            if not any(s["name"] == "composio" and "COMPOSIO_SEARCH_TOOLS" in s["tools"] for s in servers):
                if op == "inventory":
                    return result
                raise HTTPException(503, "Connect the Composio MCP server in Codex first.")
            try:
                search = host.call("SEARCH_TOOLS", {"session": {"generate_id": True}, "queries": [
                    {"use_case": "List recent Outlook inbox messages, Gmail metadata and Google Drive file names"}]})
                session = search["session"]["id"]
                active = accounts(host, session)
            except Exception:
                if op == "inventory":
                    result["error"] = "Composio did not report account status. Check the host login."
                    return result
                raise
            if op == "inventory":
                result["accounts"] = {k:[account_label(a,i) for i,a in enumerate(group)] for k,group in active.items()}
                return result
            if op == "connect":
                r = host.call("MANAGE_CONNECTIONS", {"session_id": session,
                              "toolkits": [{"name": service, "action": "add"}]})["results"][service]
                url = r["redirect_url"]
                u = urlsplit(url)
                if u.scheme != "https" or not (u.hostname == "composio.dev" or u.hostname.endswith(".composio.dev")):
                    raise ValueError()
                return {"url": url}
            group = active.get(service, [])
            matches = [a for i,a in enumerate(group) if account_label(a,i) == data.get("account")]
            if op != "preview" or len(matches) != 1:
                raise HTTPException(409, "Refresh connections and choose one active account first.")
            slug, args = READS[service]
            r = host.call("MULTI_EXECUTE_TOOL", {"session_id": session, "sync_response_to_workbench": False,
                          "tools": [{"tool_slug": slug, "arguments": args, "account": matches[0]["id"]}]})
            return {"rows": parse_rows(service, r["results"][0]["response"]["data"])}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "The host did not return a usable response. Check Codex and Composio or import an export.")
