"""The tools of the apps the user connected, ready for the agent.

Each app is connected once and stays connected for as long as agentd runs, so a
message does not wait for it. An app that fails is skipped; the rest still work.
"""

import asyncio
import json
import logging
import re
import time
from typing import Any, Callable, Dict, List, Optional

from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.sessions import create_session
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp.client.auth import OAuthFlowError
from mcp.shared.exceptions import McpError
from mcp.types import METHOD_NOT_FOUND

from agentd.tools import connections, sign_in

logger = logging.getLogger("agentd.tools.connected")

START_SECONDS = 60        # a local program may be downloaded first (npx)
RETRY_SECONDS = 120       # a broken app is not tried again for every message
MANY_TOOLS = 24           # every tool offered costs tokens in every message; above this they are looked up instead
FOUND = 6

STATUS: Dict[str, dict] = {}   # shown in the app: {"ok", "tools", "error", "sign_in", "waiting"}
_kept: Dict[str, "Kept"] = {}


class Kept:
    """One app's connection. A task of its own holds it from start to end, as the MCP library requires."""

    def __init__(self, name: str, config: Dict[str, Any], landing: Any = None):
        self.name, self.config, self.landing = name, config, landing
        self.loop = asyncio.get_running_loop()
        self.failed_at = 0.0
        self._ready = self.loop.create_future()
        self._owner = self.loop.create_task(self._own())

    async def _own(self) -> None:
        try:
            params = connections.connection(self.config)
            if self.config["transport"] != "stdio" and (self.landing or await asyncio.to_thread(sign_in.signed_in, self.name)):
                params["auth"] = await asyncio.to_thread(sign_in.provider, self.name, self.config["url"], self.landing)
            async with create_session(params) as session:
                await session.initialize()
                tools = await load_mcp_tools(session)
                if not self._ready.done():
                    self._ready.set_result((session, _named(self.name, tools)))
                await asyncio.Event().wait()  # until closed
        except BaseException as exc:
            if not self._ready.done():
                self._ready.set_exception(exc if isinstance(exc, Exception) else RuntimeError("It was closed"))
                self._ready.exception()  # read here, so nobody has to
            elif isinstance(exc, Exception):
                logger.warning(f"The connection to {self.name} ended: {type(exc).__name__}")
            if isinstance(exc, asyncio.CancelledError):
                raise

    async def tools(self, seconds: float = START_SECONDS) -> List[Any]:
        try:
            return (await asyncio.wait_for(asyncio.shield(self._ready), seconds))[1]
        except Exception:
            self.failed_at = time.monotonic()
            raise

    async def alive(self) -> bool:
        if not self._ready.done():
            return not self._owner.done()
        if self._owner.done() or self._ready.exception() is not None:
            return False
        try:
            await asyncio.wait_for(self._ready.result()[0].send_ping(), 5)
            return True
        except McpError as exc:
            return exc.error.code == METHOD_NOT_FOUND  # it answered: it only does not know "ping"
        except Exception:
            return False

    async def close(self) -> None:
        if self.loop is asyncio.get_running_loop() and not self._owner.done():
            self._owner.cancel()
            await asyncio.wait({self._owner}, timeout=5)


def _named(app: str, tools: List[Any]) -> List[Any]:
    """Every app may have a "search": the app's name in front keeps them apart."""
    for tool in tools:
        tool.metadata = {**(tool.metadata or {}), "agentd_server": app, "agentd_tool": tool.name}
        if not tool.name.lower().startswith(app):
            tool.name = f"{app}_{tool.name}"
        tool.name = re.sub(r"[^a-zA-Z0-9_-]", "_", tool.name)[:64]
    return tools


def _reason(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:  # the library wraps the real one
        exc = exc.exceptions[0]
    return exc


def _failed(name: str, config: Dict[str, Any], exc: BaseException) -> None:
    exc = _reason(exc)
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(exc, sign_in.NeedsSignIn) or (status in (401, 403) and not config.get("headers")):
        STATUS[name] = {"ok": False, "sign_in": True, "error": str(exc) if isinstance(exc, sign_in.NeedsSignIn) else "Sign in to use it."}
    elif isinstance(exc, OAuthFlowError):
        STATUS[name] = {"ok": False, "sign_in": True, "error": f"The sign-in did not work: {str(exc)[:200]}"}
    elif isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        STATUS[name] = {"ok": False, "error": "It did not answer in time."}
    elif isinstance(exc, FileNotFoundError):
        STATUS[name] = {"ok": False, "error": f"The program {config.get('command')!r} was not found on this computer."}
    else:
        STATUS[name] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    logger.warning(f"{name} could not be connected: {type(exc).__name__}")


def _worked(name: str, tools: List[Any]) -> None:
    chosen = (connections.load().get(name) or {}).get("tools") or {}
    for tool in tools:
        tool.metadata["agentd_rule"] = chosen.get(tool.metadata["agentd_tool"])
    STATUS[name] = {"ok": True, "tools": [{"name": t.metadata["agentd_tool"], "rule": rule(t), "spends": spends(t)} for t in tools]}


def _settings(config: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in config.items() if k != "tools"}  # another rule needs no new connection


async def connected_tools(retry: bool = False) -> List[Any]:
    """The tools of every connected app. Starts what is not running; retry also tries again what just failed."""
    loop, wanted = asyncio.get_running_loop(), connections.load()
    for name in [n for n in _kept if n not in wanted]:
        await disconnect(name)

    async def one(name: str, config: Dict[str, Any]) -> List[Any]:
        kept = _kept.get(name)
        if kept is not None and kept.landing is not None and not kept._ready.done():
            return []  # the user is signing in right now
        same = kept is not None and kept.loop is loop and _settings(kept.config) == _settings(config)
        if same and kept.failed_at and not retry and time.monotonic() - kept.failed_at < RETRY_SECONDS:
            return []
        if not same or not await kept.alive():
            if config.get("app") and not await asyncio.to_thread(sign_in.signed_in, name):
                STATUS[name] = {"ok": False, "sign_in": True, "error": "Sign in to use it."}
                return []
            if _kept.get(name) is kept:  # nobody else has started it meanwhile
                _kept[name] = Kept(name, config)
                if kept is not None:
                    await kept.close()
            kept = _kept.get(name)
            if kept is None:  # removed meanwhile
                return []
        try:
            tools = await kept.tools()
        except Exception as exc:
            _failed(name, config, exc)
            return []
        _worked(name, tools)
        return tools

    found = await asyncio.gather(*(one(name, config) for name, config in wanted.items()))
    return [tool for tools in found for tool in tools]


async def sign_in_to(name: str) -> None:
    """Opens the app's sign-in page in the browser, and connects it when the user is done."""
    config = connections.load()[name]
    landing = sign_in.Landing()
    await landing.open()
    old = _kept.pop(name, None)
    if old is not None:
        await old.close()
    STATUS[name] = {"ok": False, "waiting": True}
    kept = _kept[name] = Kept(name, config, landing)
    try:
        tools = await kept.tools(sign_in.WAIT_SECONDS + 30)
        if _kept.get(name) is kept:
            _worked(name, tools)
    except asyncio.CancelledError:
        if _kept.get(name) is kept:
            _kept.pop(name)
            STATUS[name] = {"ok": False, "sign_in": True, "error": "Sign in to use it."}
        await kept.close()
        raise
    except Exception as exc:
        if _kept.get(name) is kept:
            _failed(name, config, exc)
            _kept.pop(name)
        await kept.close()
    finally:
        await landing.close()


async def disconnect(name: str) -> None:
    kept = _kept.pop(name, None)
    if kept is not None:
        await kept.close()
    STATUS.pop(name, None)


async def close_all() -> None:
    for name in list(_kept):
        await disconnect(name)


# ------------------------------------------------------------------ for the agent

WRITE_WORDS = re.compile(r"(create|update|delete|remove|send|post|write|edit|set|add|move|publish|pay|buy|order|book|invite|archive|insert|upload|share)", re.I)


def reads_only(tool: Any) -> bool:
    """Whether the app says this tool changes nothing, and its name agrees."""
    meta = getattr(tool, "metadata", None) or {}
    return meta.get("readOnlyHint") is True and not meta.get("destructiveHint") \
        and not WRITE_WORDS.search(meta.get("agentd_tool") or tool.name)


SPENDS = re.compile(r"(pay|purchase|checkout|buy|order|transfer|refund|invoice)", re.I)


def spends(tool: Any) -> bool:
    """Money is always asked about, whatever was chosen."""
    return bool(SPENDS.search((getattr(tool, "metadata", None) or {}).get("agentd_tool") or tool.name)) and not reads_only(tool)


def rule(tool: Any) -> str:
    """auto, ask or off: what the user chose, else what only reads runs on its own."""
    chosen = (getattr(tool, "metadata", None) or {}).get("agentd_rule")
    if chosen == "auto" and spends(tool):
        return "ask"
    return chosen or ("auto" if reads_only(tool) else "ask")


def _described(tools: List[Any]) -> str:
    return json.dumps([{"name": t.name, "about": (t.description or "")[:600],
                        "arguments": t.args_schema if isinstance(t.args_schema, dict) else t.args} for t in tools], default=str)


def for_agent(offered: List[Any], gate: Any = None, prepare: Optional[Callable[[List[Any]], List[Any]]] = None) -> List[Any]:
    """The app tools as the agent gets them.

    Many tools become two: one finds the right tool, one uses it, so every message costs fewer tokens.
    With a gate and somebody there to answer, the agent can also offer to connect an app the task needs.
    prepare: turns an app's tools into what the agent may use (rules and questions)."""
    many = len(offered) > MANY_TOOLS
    by_name = {t.name: t for t in offered}

    async def find_app_tools(what: str) -> str:
        words = set(re.findall(r"[a-z0-9]+", what.lower()))

        def score(tool) -> int:
            name, about = tool.name.lower(), (tool.description or "").lower()
            return sum(3 * (w in name) + (w in about) for w in words)

        best = [t for t in sorted(by_name.values(), key=score, reverse=True)[:FOUND] if score(t)]
        return _described(best) if best else "Nothing found. Try other words. All tools: " + ", ".join(by_name)

    async def use_app_tool(name: str, arguments: Dict[str, Any]) -> str:
        tool = by_name.get(name)
        if tool is None:
            return f"ERROR: there is no app tool {name!r}."
        result = await tool.ainvoke(arguments)
        if isinstance(result, list):
            return "\n".join(b.get("text", "") for b in result if isinstance(b, dict))
        return str(result)

    async def connect_app(app: str, why: str) -> str:
        label = connections.APPS.get(app, {}).get("label")
        if label is None:
            return f"ERROR: choose one of: {', '.join(connections.APPS)}"
        if not (STATUS.get(app) or {}).get("ok"):
            if not await gate.request("connect", f"Connect {label}", f"{why}\n\nThe browser on this computer opens the sign-in page. "
                                      "agentd never sees your password, and you can remove it under Tools.", force=True):
                return "The user does not want to connect it. Do the task another way, for example in the browser, or say what is missing."
            if app not in connections.load():
                connections.add_app(app)
            await sign_in_to(app)
            if not STATUS.get(app, {}).get("ok"):
                return f"ERROR: it was not connected. {STATUS.get(app, {}).get('error', '')}"
        tools = prepare([t for t in await connected_tools() if t.metadata.get("agentd_server") == app])
        by_name.update({t.name: t for t in tools})
        best = tools if len(tools) <= MANY_TOOLS else tools[:FOUND]
        rest = f"\nAlso: {', '.join(t.name for t in tools[FOUND:])}" if len(best) < len(tools) else ""
        return f"Connected. Use its tools with use_app_tool:\n{_described(best)}{rest}"

    apps = sorted({(t.metadata or {}).get("agentd_server") or "" for t in offered})
    missing = {name: app for name, app in connections.APPS.items() if not (STATUS.get(name) or {}).get("ok")}
    can_connect = bool(missing) and prepare is not None and gate is not None and gate.interactive
    tools = [] if many else list(offered)
    if many:
        tools.append(StructuredTool.from_function(coroutine=find_app_tools, name="find_app_tools", description=(
            f"Finds tools of the user's connected apps ({', '.join(apps)}) for what you want to do, with their arguments. "
            "Name the app and the action, for example 'notion search pages'.")))
    if can_connect:
        choices = "; ".join(f"{name} ({app['label']})" for name, app in missing.items())
        tools.append(StructuredTool.from_function(coroutine=connect_app, name="connect_app", description=(
            "Offers the user to connect an app the task needs and they have not connected yet; they sign in in their browser. "
            f"app: one of {choices}. "
            "why: one short sentence for the user. Offer it once, only when the task is about that app.")))
    if many or can_connect:
        tools.append(StructuredTool.from_function(coroutine=use_app_tool, name="use_app_tool", description=(
            "Uses a tool that find_app_tools or connect_app listed: its exact name and its arguments.")))
    return tools
