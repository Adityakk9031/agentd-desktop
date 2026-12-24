"""Signing in to an app the way Claude and ChatGPT do it: in the browser, once.

You click Connect, the app's own website asks you to sign in and to allow
agentd, and it hands agentd a token. agentd never sees your password. The token
is kept in the system keychain and renewed by itself, so the app stays connected.

This is OAuth 2.1 with PKCE as the MCP standard describes it; the protocol part
is the MCP Python SDK's (MIT). Here are the browser, the page it returns to, and
keeping the tokens.
"""

import asyncio
import json
import logging
import os
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlsplit

from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata, OAuthToken, ProtectedResourceMetadata

from agentd.safety import keys

logger = logging.getLogger("agentd.tools.sign_in")

WAIT_SECONDS = 300
PAGE = ("<!doctype html><meta charset=utf-8><title>agentd</title><body style=\"font:17px system-ui;margin:18vh auto;max-width:26em;text-align:center\">"
        "<h2>{title}</h2><p>{text}</p>")


class NeedsSignIn(RuntimeError):
    """The app wants the user to sign in (again)."""


# ------------------------------------------------------------------ keeping tokens

def _file() -> Path:
    from agentd.tools.connections import store_path

    return store_path().with_name("app_sign_ins.json")


def _read_file() -> Dict[str, Any]:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load(name: str) -> Dict[str, Any]:
    text = keys.load_secret(name)
    if text is None:
        return _read_file().get(name) or {}
    try:
        return json.loads(text)
    except ValueError:
        return {}


def save(name: str, data: Dict[str, Any]) -> None:
    if keys.store_secret(name, json.dumps(data)):
        return
    everything = {**_read_file(), name: data}  # no keychain on this computer: a file only this user can read
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.touch(mode=0o600)
    temp.write_text(json.dumps(everything), encoding="utf-8")
    os.replace(temp, path)


def forget(name: str) -> None:
    keys.delete_secret(name)
    everything = _read_file()
    if everything.pop(name, None) is not None:
        _file().write_text(json.dumps(everything), encoding="utf-8")


# ------------------------------------------------------------------ the browser

def _safe(url: str) -> bool:
    """Only a real web address is ever opened: the address comes from the other side."""
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname) or (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1"))


class Landing:
    """The page on this computer that the app's website sends the user back to. It answers once."""

    def __init__(self) -> None:
        self.state = ""
        self.url = ""
        self._server: Any = None
        self._answer: Any = None
        self.closed = False

    async def open(self) -> str:
        self._answer = asyncio.get_running_loop().create_future()
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.url = f"http://localhost:{self._server.sockets[0].getsockname()[1]}/callback"
        return self.url

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), 10)
            method, target = (line.decode("latin-1").split(" ") + ["", ""])[:2]
            asked = urlsplit(target)
            query = {k: v[0] for k, v in parse_qs(asked.query).items()}
            # Another page could guess this address; only the answer to our own question counts
            ours = method == "GET" and asked.path == "/callback" and self.state and query.get("state") == self.state
            if not ours:
                status, page = "404 Not Found", PAGE.format(title="Nothing here", text="Go back to agentd and click Connect again.")
            elif query.get("code"):
                status, page = "200 OK", PAGE.format(title="You are signed in", text="You can close this tab and go back to agentd.")
            else:
                status, page = "200 OK", PAGE.format(title="Not connected", text="You can close this tab. In agentd you can try again.")
            body = page.encode("utf-8")
            writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
                         "Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\n\r\n".encode("latin-1") + body)
            await writer.drain()
            if ours and not self._answer.done():
                self._answer.set_result(query)
        except (asyncio.TimeoutError, OSError, ValueError):
            pass
        finally:
            writer.close()

    async def show(self, url: str) -> None:
        if self.closed:  # connected long ago: never open the browser by surprise
            raise NeedsSignIn("Sign in again to keep using it.")
        if not _safe(url):
            raise RuntimeError("The app gave an unsafe sign-in address, so it was not opened.")
        self.state = (parse_qs(urlsplit(url).query).get("state") or [""])[0]
        await asyncio.to_thread(webbrowser.open, url)

    async def answer(self) -> tuple:
        query = await asyncio.wait_for(self._answer, WAIT_SECONDS)
        if not query.get("code"):
            raise NeedsSignIn("You did not allow it on the app's page.")
        return query["code"], query.get("state")

    async def close(self) -> None:
        self.closed = True
        if self._server is not None:
            self._server.close()


# ------------------------------------------------------------------ the protocol

class _Store:
    """What the SDK asks to keep."""

    def __init__(self, name: str):
        self.name = name
        self.data = load(name)
        self.provider: Any = None

    async def get_tokens(self) -> Optional[OAuthToken]:
        return OAuthToken.model_validate(self.data["tokens"]) if self.data.get("tokens") else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        if not tokens.refresh_token:  # "keep using the old one"
            tokens.refresh_token = (self.data.get("tokens") or {}).get("refresh_token")
        self.data["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        self.data["until"] = time.time() + tokens.expires_in if tokens.expires_in else None
        context = self.provider.context if self.provider else None
        for name, about in (("metadata", context and context.oauth_metadata), ("resource", context and context.protected_resource_metadata)):
            if about:
                self.data[name] = about.model_dump(mode="json", exclude_none=True)
        await asyncio.to_thread(save, self.name, self.data)

    async def get_client_info(self) -> Optional[OAuthClientInformationFull]:
        return OAuthClientInformationFull.model_validate(self.data["client"]) if self.data.get("client") else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.data["client"] = client_info.model_dump(mode="json", exclude_none=True)
        await asyncio.to_thread(save, self.name, self.data)


class SignedIn(OAuthClientProvider):
    """The SDK's sign-in, which also remembers across restarts when a token ends and where it is renewed."""

    async def _initialize(self) -> None:
        await super()._initialize()
        kept = self.context.storage.data
        if kept.get("metadata"):
            self.context.oauth_metadata = OAuthMetadata.model_validate(kept["metadata"])
        if kept.get("resource"):
            self.context.protected_resource_metadata = ProtectedResourceMetadata.model_validate(kept["resource"])
        if kept.get("until"):
            self.context.token_expiry_time = kept["until"]


def signed_in(name: str) -> bool:
    return bool(load(name).get("tokens"))


def provider(name: str, url: str, landing: Optional[Landing] = None) -> SignedIn:
    """Signs requests to one app. With a landing page it may open the browser; without, it never does."""
    async def not_now(*_url: str) -> Any:
        raise NeedsSignIn("Sign in again to keep using it.")

    store = _Store(name)
    if landing is not None:
        store.data = {}  # start afresh: the return address is new each time
    back = landing.url if landing else (store.data.get("client", {}).get("redirect_uris") or ["http://localhost/callback"])[0]
    store.provider = SignedIn(
        url, OAuthClientMetadata(client_name="agentd", redirect_uris=[back], token_endpoint_auth_method="none"),
        store, landing.show if landing else not_now, landing.answer if landing else not_now, timeout=WAIT_SECONDS)
    return store.provider
