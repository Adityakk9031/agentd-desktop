"""MCP tool utilities.

The built-in tool server is started once and kept running: starting it takes
seconds, which every message used to pay. The user's own MCP servers are
connected for each task.
"""

import asyncio
import logging
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, List

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from langchain_mcp_adapters.tools import load_mcp_tools

logger = logging.getLogger("agentd.tools.mcp_tools")

# The built-in tool server runs as a module of this package. cwd is the
# directory that contains the `agentd` package, so it also starts from a
# source checkout that has not been pip-installed.
PACKAGE_PARENT = Path(__file__).resolve().parents[2]

if getattr(sys, "frozen", False):
    # Inside the installed app there is no Python to run "-m": the app's own exe starts the server
    server_params = StdioServerParameters(command=sys.executable, args=["mcp"])
else:
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "agentd.tools.mcp_server"],
        cwd=str(PACKAGE_PARENT),
    )


class BuiltInTools:
    """The built-in tool server, kept running for as long as the event loop it was started in.

    One task owns the connection from start to end, as the MCP library requires;
    the tools can be called from any task.
    """

    def __init__(self) -> None:
        self._loop: Any = None
        self._owner: Any = None
        self._ready: Any = None

    async def get(self) -> List[Any]:
        """The tools; starts the server if it is not running. Raises when it cannot be started."""
        loop = asyncio.get_running_loop()
        if self._loop is loop and self._ready is not None and self._ready.done() and not await self._alive():
            await self.close()
        if self._loop is not loop or self._ready is None:
            self._loop, self._ready = loop, loop.create_future()
            self._owner = loop.create_task(self._own(self._ready))
        try:
            return list((await asyncio.shield(self._ready))[1])
        except Exception:
            self._ready = None  # try again next time
            raise

    async def _alive(self) -> bool:
        if self._ready.cancelled() or self._ready.exception() is not None or self._owner.done():
            return False
        try:
            await asyncio.wait_for(self._ready.result()[0].send_ping(), timeout=5)
            return True
        except Exception:
            return False

    async def _own(self, ready: Any) -> None:
        try:
            async with stdio_client(server_params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                tools = await load_mcp_tools(session)
                logger.info(f"Loaded {len(tools)} tools from MCP server (kept running)")
                ready.set_result((session, tools))
                await asyncio.Event().wait()  # until cancelled
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc if isinstance(exc, Exception) else RuntimeError("The tool server was stopped"))
                ready.exception()  # read here, so nobody has to
            elif isinstance(exc, Exception):
                logger.warning(f"The built-in tool server stopped: {exc}")
            if isinstance(exc, asyncio.CancelledError):
                raise

    async def close(self) -> None:
        owner, self._owner, self._ready = self._owner, None, None
        if owner is not None and not owner.done():
            owner.cancel()
            await asyncio.wait({owner}, timeout=5)


built_in = BuiltInTools()


@asynccontextmanager
async def mcp_tools_session():
    """
    Yield the built-in tools and the tools of the user's own MCP servers.

    Yields [] when the server cannot be started, so the pipeline can fall back
    to direct tool instances. Errors raised by the *caller* inside the
    ``async with`` block propagate unchanged (they are not swallowed or turned
    into a second yield).
    """
    stack = AsyncExitStack()
    tools: List[Any] = []
    try:
        tools = await built_in.get()
    except Exception as exc:
        logger.error(f"Failed to load MCP tools from server: {exc}")
        tools = []

    # The user's own MCP servers. One that fails is skipped; the rest still load.
    tools = list(tools) + await _load_user_servers(stack)

    try:
        yield tools
    finally:
        try:
            await stack.aclose()
        except Exception as close_exc:  # pragma: no cover - best-effort cleanup
            logger.warning(f"Error closing MCP session: {close_exc}")


async def get_mcp_tools() -> List[Any]:
    """Load the tool list (names, descriptions, schemas) and close the session.

    The returned tools are only good for describing tools to the planner; they
    cannot be invoked after the session closes.
    """
    async with mcp_tools_session() as tools:
        return list(tools)


# Status of the user's servers at the last load, shown in the app
SERVER_STATUS: dict = {}


async def _load_user_servers(stack: AsyncExitStack) -> List[Any]:
    from langchain_mcp_adapters.sessions import create_session

    from agentd.tools import connections

    loaded: List[Any] = []
    taken = set()
    for name, config in connections.load().items():
        try:
            session = await asyncio.wait_for(stack.enter_async_context(create_session(connections.connection(config))), 30)
            await asyncio.wait_for(session.initialize(), 30)
            server_tools = await load_mcp_tools(session)
        except Exception as exc:
            SERVER_STATUS[name] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            logger.warning(f"MCP server '{name}' could not be loaded: {exc}")
            continue
        for tool in server_tools:
            if tool.name in taken:
                continue
            taken.add(tool.name)
            tool.metadata = {**(tool.metadata or {}), "agentd_server": name}
            loaded.append(tool)
        SERVER_STATUS[name] = {"ok": True, "tools": len(server_tools)}
        logger.info(f"Loaded {len(server_tools)} tools from MCP server '{name}'")
    return loaded
