"""Local, bounded MCP stdio bridge. No listener, no arbitrary URLs or shell.

The owner explicitly launches this process on the Kingdom host. The local
credential is never returned over MCP. A remote OAuth gateway is not included.
"""
import json
import os
import re
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

VERSION = "2025-11-25"
MAX_BYTES = 65536
IDENT = re.compile(r"[A-Za-z0-9_-]{1,128}")


def connector_contract():
    return {
        "contract": "kingdom-mcp-local-v1",
        "transport": "stdio",
        "protocol": VERSION,
        "read_tools": ["kingdom_status", "kingdom_task_status"],
        "optional_task_tools": [],
        "client_connection": "unknown",
        "remote_http": False,
        "browser_control": False,
        "desktop_control": False,
    }


def tool(name, description, properties=None, required=None, read_only=True):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties or {},
                            "required": required or [], "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": False,
                            "idempotentHint": True, "openWorldHint": False}}


TOOLS = [
    tool("kingdom_status", "Read actual Kingdom runtime state; not host or browser control."),
    tool("kingdom_task_status", "Read status of an exact task without returning prompts, files or secrets.",
         {"task_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,128}$"}}, ["task_id"]),
]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LocalAPI:
    def __init__(self, base, token_file):
        parsed = urlsplit(base)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}
                or parsed.username or parsed.password or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment or parsed.port is None):
            raise ValueError("Explicit numeric loopback HTTP endpoint required")
        path = Path(token_file)
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise ValueError("Connector requires verified POSIX token-file permissions; Windows enrollment is not enabled")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or (info.st_mode & 0o077 or info.st_uid != os.geteuid() or info.st_nlink != 1):
                raise ValueError("Token file must belong to the launching user and be private")
            self._token = handle.read(513).decode().strip()
        if not 32 <= len(self._token) <= 512 or any(c.isspace() for c in self._token):
            raise ValueError("Invalid local credential")
        self.base = base.rstrip("/")
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, method, path, payload=None):
        if not ((method == "GET" and (path == "/status" or re.fullmatch(r"/tasks/[A-Za-z0-9_-]{1,128}", path)))):
            raise ValueError("Endpoint not in connector contract")
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.base + path, data=data, method=method,
                          headers={"Authorization": "Bearer " + self._token,
                                   "Content-Type": "application/json", "X-Kingdom-Request": "1"})
        with self.opener.open(request, timeout=8) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Upstream response exceeds connector limit")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError("Invalid upstream response")
        return value


def task_summary(raw, expected=None):
    ident, status = raw.get("id"), raw.get("status")
    if not isinstance(ident, str) or not IDENT.fullmatch(ident) or (expected is not None and ident != expected):
        raise ValueError("Task identity mismatch")
    if not isinstance(status, str) or status.lower() not in {
        "queued", "running", "waiting_approval", "completed", "failed", "cancelled", "recovery_required", "unknown"
    }:
        raise ValueError("Task state unavailable")
    return {"task_id": ident, "status": status, "execution_verified": None,
            "scope": "authoritative task state only; separate receipt required"}


class Bridge:
    def __init__(self, api, allow_workspace_list=False):
        self.api = api
        if allow_workspace_list:
            raise ValueError("Mutation disabled until scoped client identity and independent owner approval are verified")
        self.allow_workspace_list = False
        self.initialized = False
        self.shutdown_requested = False
        self.exiting = False

    def invoke(self, name, args):
        if not isinstance(args, dict):
            raise ValueError("Invalid arguments")
        if name == "kingdom_status" and not args:
            raw = self.api.call("GET", "/status")
            return {"running": raw.get("running") if type(raw.get("running")) is bool else None,
                    "scheduler_running": raw.get("scheduler_running") if type(raw.get("scheduler_running")) is bool else None,
                    "version": raw.get("version") if isinstance(raw.get("version"), str) and re.fullmatch(r"[A-Za-z0-9._+-]{1,80}", raw["version"]) else None}
        if name == "kingdom_task_status" and set(args) == {"task_id"}:
            ident = args["task_id"]
            if isinstance(ident, str) and IDENT.fullmatch(ident):
                return task_summary(self.api.call("GET", "/tasks/" + ident), ident)
        raise ValueError("Unsupported tool or arguments")

    def handle(self, msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        ident = msg.get("id")
        method = msg["method"]
        params = msg.get("params", {})
        if "id" not in msg:
            if method == "notifications/initialized" and self.initialized:
                return None
            if method == "notifications/exit":
                self.exiting = True
                return None
            return None  # Notifications never execute tools.
        response = {"jsonrpc": "2.0", "id": ident}
        if type(ident) not in {int, str} or not isinstance(params, dict):
            return {**response, "error": {"code": -32600, "message": "Invalid Request"}}
        if method == "initialize":
            client = params.get("clientInfo")
            if (self.initialized or params.get("protocolVersion") != VERSION
                    or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(client, dict)
                    or not isinstance(client.get("name"), str) or not client["name"]
                    or not isinstance(client.get("version"), str) or not client["version"]):
                return {**response, "error": {"code": -32600, "message": "Unsupported or invalid initialization"}}
            self.initialized = True
            result = {"protocolVersion": VERSION, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "Kingdom scoped local connector", "version": "0.1.0"}}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return {**response, "error": {"code": -32002, "message": "Initialize first"}}
        elif self.shutdown_requested:
            return {**response, "error": {"code": -32000, "message": "Server is shutting down"}}
        elif method == "shutdown":
            self.shutdown_requested = True
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS[:2]}
        elif method == "tools/call":
            try:
                output = self.invoke(params.get("name"), params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": json.dumps(output)}], "isError": False}
            except Exception:
                # Upstream bodies, credentials, paths and arbitrary exception text never reach a client.
                result = {"content": [{"type": "text", "text": "Operation rejected or outcome unavailable. Inspect Kingdom before retrying."}], "isError": True}
        else:
            return {**response, "error": {"code": -32601, "message": "Method not found"}}
        return {**response, "result": result}


def parse_line(raw, bridge):
    """Parse one bounded stdio frame without letting pathological nesting kill the process."""
    try:
        return bridge.handle(json.loads(raw))
    except (ValueError, UnicodeError, RecursionError):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}


def main():
    api = LocalAPI(os.environ["KINGDOM_CONNECTOR_URL"], os.environ["KINGDOM_CONNECTOR_TOKEN_FILE"])
    bridge = Bridge(api, os.getenv("KINGDOM_CONNECTOR_WORKSPACE_LIST") == "1")
    while True:
        line = sys.stdin.buffer.readline(MAX_BYTES + 1)
        if not line:
            break
        if len(line) > MAX_BYTES:
            break  # Never interpret the tail of an oversized request.
        answer = parse_line(line, bridge)
        if answer is not None:
            print(json.dumps(answer, separators=(",", ":")), flush=True)
        if bridge.exiting:
            break


if __name__ == "__main__":
    main()
