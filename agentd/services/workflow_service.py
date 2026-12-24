"""Runs tasks: one tool-using agent, or a team of agents."""

import logging
from typing import Any, Dict

from agentd.tools.connected import connected_tools

logger = logging.getLogger("agentd.services.workflow_service")


class WorkflowService:
    """Runs the agent (or a team) with the tools of the connected apps."""

    async def run_agent(self, user_task: str, on_event=None, gate=None, history=None, spoken=False) -> Dict[str, Any]:
        """Run a task with the tool-using agent (files, commands, browser, connected services)."""
        from agentd.runtime.agent import Agent

        logger.info(f"Starting agent for task: '{user_task}'")
        result = await Agent().run(user_task, await connected_tools(), gate=gate, on_event=on_event, history=history,
                                   spoken=spoken)
        _keep(user_task, result)
        return result

    async def run_team(self, user_task: str, on_event=None, gate=None) -> Dict[str, Any]:
        """Run a task in team mode: supervisor, tool-using agents, lead."""
        from agentd.runtime.team import Team
        from agentd.safety.audit_log import AuditLog

        logger.info(f"Starting team for task: '{user_task}'")
        from agentd.computer.tools import build_computer_tools
        from agentd.runtime.agent import offer_connected
        from agentd.safety.gate import ActionGate
        from agentd.safety.permissions import PermissionPolicy

        gate = gate or ActionGate(interactive=False)  # nobody to ask: only looking is possible
        tools = offer_connected(await connected_tools(), PermissionPolicy.from_env(), gate)[0] + build_computer_tools(gate)
        result = await Team(audit_log=AuditLog()).run(user_task, tools, on_event=on_event)
        _keep(user_task, result)
        return result


def _keep(task: str, result: Dict[str, Any]) -> None:
    """Save a finished task and its answer so later tasks can recall it."""
    if "model" in result and not result["model"]:  # the agent failed before any model answered
        return
    if any(action.get("tool") == "forget" and action.get("ok") for action in result.get("actions") or []):
        return  # keeping "forget that my sister is Meera" would keep exactly that
    try:
        from agentd.runtime.recall import save_conversation

        save_conversation(task, result.get("final_answer") or "", result.get("journal") or "")
    except Exception as exc:
        logger.warning(f"Could not save the conversation for recall: {exc}")
