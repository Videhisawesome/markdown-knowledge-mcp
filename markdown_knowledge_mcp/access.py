"""Per-person access links for the HTTP server.

Each person gets their own link, https://your-host/mcp/<key>. Claude and ChatGPT
custom connectors accept a plain URL, so the key travels in the path. Giving each
person a separate key means one link can be withdrawn without changing the others,
and the log says whose link was used.
"""

from __future__ import annotations

import hmac
import logging
import re
from typing import Awaitable, Callable

Scope = dict
ASGIApp = Callable[[dict, Callable, Callable], Awaitable[None]]

KEY = re.compile(r"[A-Za-z0-9_-]{24,128}")
NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KEYED_PATH = re.compile(r"/mcp/([^/]+)/?")
log = logging.getLogger("markdown_knowledge_mcp.access")


class AccessError(ValueError):
    pass


def load_access_keys(spec: str) -> dict[str, str]:
    """Parse ``name:key,name:key`` into {key: name}."""
    keys: dict[str, str] = {}
    for entry in filter(None, (part.strip() for part in spec.split(","))):
        name, sep, key = entry.partition(":")
        if not sep or not NAME.fullmatch(name):
            raise AccessError("write each entry as name:key, for example alex:<key>")
        if not KEY.fullmatch(key):
            raise AccessError(f"the key for {name} must be 24 to 128 letters, digits, - or _")
        if key in keys:
            raise AccessError(f"{name} shares a key with {keys[key]}; give each person their own")
        keys[key] = name
    return keys


def _match(candidate: str, keys: dict[str, str]) -> str | None:
    found = None
    for key, name in keys.items():
        if hmac.compare_digest(candidate.encode(), key.encode()):
            found = name
    return found


async def _plain(send: Callable, status: int, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
    await send({"type": "http.response.body", "body": body})


def guarded_app(app: ASGIApp, keys: dict[str, str], *, public: bool = False) -> ASGIApp:
    """Serve /mcp/<key> (and /mcp when public) from ``app``; refuse everything else."""

    async def guarded(scope: Scope, receive: Callable, send: Callable) -> None:
        if scope["type"] == "lifespan":
            await app(scope, receive, send)
            return
        if scope["type"] != "http":
            return
        path = scope["path"]
        if path == "/healthz":
            await _plain(send, 200, b"ok")
            return
        if public and path in ("/mcp", "/mcp/"):
            await app(dict(scope, path="/mcp", raw_path=b"/mcp"), receive, send)
            return
        match = KEYED_PATH.fullmatch(path)
        name = _match(match.group(1), keys) if match else None
        if name is None:
            await _plain(send, 404, b"Not found")
            return
        if scope.get("method") == "POST":
            log.info("request via %s's link", name)
        await app(dict(scope, path="/mcp", raw_path=b"/mcp"), receive, send)

    return guarded
