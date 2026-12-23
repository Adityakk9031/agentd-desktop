"""Tests against a REAL MCP stdio session (no network, no API keys).

These exist because fakes once hid that the real adapter tools are
async-only. They start mcp_server.py as a subprocess and call real tools
with inputs that fail validation locally, so no external API is contacted.
"""

import pytest

import json

from agentd.tools.langchain_tools import mcp_tools_session


@pytest.mark.asyncio
async def test_real_session_loads_tools():
    async with mcp_tools_session() as tools:
        names = {t.name for t in tools}
    assert {"github_search_repos", "discord_get_messages", "slack_get_messages"} <= names


@pytest.mark.asyncio
async def test_real_tool_failure_is_reported_as_failure():
    """A real tool returning {"ok": false} must reach the agent as a failure."""
    from agentd.runtime.agent import _tool_failed
    from agentd.models.client import message_text

    async with mcp_tools_session() as tools:
        tool = next(t for t in tools if t.name == "discord_list_channels")
        raw = await tool.ainvoke({"guild_id": "not-a-snowflake"})
    text = raw if isinstance(raw, str) else "".join(b.get("text", "") for b in raw if isinstance(b, dict))
    assert _tool_failed(text)
    # Without a Discord token the tool refuses earlier; either way it is a reported failure
    error = json.loads(text)["error"]
    assert "guild_id" in error or "DISCORD_BOT_TOKEN" in error


@pytest.mark.asyncio
async def test_caller_errors_propagate_unchanged():
    """An error inside the session block must surface as itself, not a RuntimeError."""
    with pytest.raises(ValueError, match="real cause"):
        async with mcp_tools_session():
            raise ValueError("real cause")


@pytest.mark.asyncio
async def test_the_tool_server_is_started_once_and_again_if_it_dies(monkeypatch):
    from agentd.tools import langchain_tools as module

    keeper = module.BuiltInTools()
    monkeypatch.setattr(module, "built_in", keeper)
    async with mcp_tools_session() as first:
        owner = keeper._owner
    async with mcp_tools_session() as second:
        assert keeper._owner is owner and {t.name for t in first} == {t.name for t in second}

    owner.cancel()  # the server goes away
    async with mcp_tools_session() as tools:
        assert keeper._owner is not owner
        raw = await next(t for t in tools if t.name == "discord_list_channels").ainvoke({"guild_id": "x"})
        assert raw
    await keeper.close()


@pytest.mark.asyncio
async def test_no_tool_server_means_no_tools_not_a_crash(monkeypatch):
    from agentd.tools import langchain_tools as module

    monkeypatch.setattr(module, "built_in", module.BuiltInTools())
    monkeypatch.setattr(module, "server_params", module.StdioServerParameters(command="no-such-program-here"))
    async with mcp_tools_session() as tools:
        assert not any(t.name.startswith("github_") for t in tools)
