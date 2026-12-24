"""The apps the user connected, and how to reach them.

MCP (Model Context Protocol) is how an agent borrows tools from another
program; Claude's connectors and ChatGPT's apps are the same thing. An app is
one of APPS, or any other server: a web address, or a command on this computer.

Safety: a tool the server marks read-only runs on its own; everything else
asks first (see agentd.runtime.agent). Saved in data/mcp_servers.json on
this computer; values such as tokens in ``env`` or ``headers`` stay local.
"""

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
RESERVED = {"agentd", "builtin", "browser", "desktop", "read", "write", "run", "find", "use", "web"}  # agentd's own tools start so


class ConnectionError_(ValueError):
    """Invalid connection settings."""


def store_path() -> Path:
    return Path(os.getenv("AGENTD_MCP_SERVERS") or Path("data") / "mcp_servers.json")


def load() -> Dict[str, Dict[str, Any]]:
    path = store_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _save(servers: Dict[str, Dict[str, Any]]) -> None:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(servers, indent=2), encoding="utf-8")
    os.replace(temp, path)


# Apps that let agentd sign the user in with one click (checked 24 December 2026: each offers
# sign-in and registration to any program). Everything else can be added by its address.
APPS: Dict[str, Dict[str, str]] = {
    "zapier": {"label": "Gmail, Calendar and more", "about": "Thousands of apps through your Zapier account", "url": "https://mcp.zapier.com/api/v1/connect"},
    "notion": {"label": "Notion", "about": "Notes, pages and databases", "url": "https://mcp.notion.com/mcp"},
    "canva": {"label": "Canva", "about": "Designs and presentations", "url": "https://mcp.canva.com/mcp"},
    "todoist": {"label": "Todoist", "about": "To-do lists and reminders", "url": "https://ai.todoist.net/mcp"},
    "dropbox": {"label": "Dropbox", "about": "Files in your Dropbox", "url": "https://mcp.dropbox.com/mcp"},
    "airtable": {"label": "Airtable", "about": "Tables and records", "url": "https://mcp.airtable.com/mcp"},
    "clickup": {"label": "ClickUp", "about": "Tasks and projects", "url": "https://mcp.clickup.com/mcp"},
    "linear": {"label": "Linear", "about": "Issues and projects", "url": "https://mcp.linear.app/mcp"},
    "jira": {"label": "Jira and Confluence", "about": "Tickets and team pages", "url": "https://mcp.atlassian.com/v1/mcp"},
}


def add_app(app: str) -> str:
    """Remember one of APPS. It is used once the user has signed in."""
    if app not in APPS:
        raise ConnectionError_("Unknown app.")
    servers = load()
    servers[app] = {"transport": "streamable_http", "url": APPS[app]["url"], "headers": {}, "app": app}
    _save(servers)
    return app


RULES = ("auto", "ask", "off")  # runs on its own, asks first, never used


def set_rule(name: str, tool: str, rule: str) -> None:
    """What the user chose for one tool of an app."""
    servers = load()
    if name not in servers or not tool:
        raise ConnectionError_("No app with that name.")
    if rule not in RULES:
        raise ConnectionError_(f"Choose one of: {', '.join(RULES)}")
    servers[name].setdefault("tools", {})[tool] = rule
    _save(servers)


def validate(name: str, config: Dict[str, Any]) -> Dict[str, Any]:
    """Clean settings for one server, or ConnectionError_ saying what is wrong."""
    name = (name or "").strip().lower()
    if not NAME.match(name) or name in RESERVED:
        raise ConnectionError_("Name it with lowercase letters, numbers, - or _ (for example: notion).")
    transport = (config.get("transport") or "").strip().lower()
    if transport == "stdio":
        command = (config.get("command") or "").strip()
        if not command:
            raise ConnectionError_("Enter the command that starts the server (for example: npx).")
        args = config.get("args") or []
        if isinstance(args, str):
            args = args.split()
        env = config.get("env") or {}
        if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            raise ConnectionError_("Environment values must be text.")
        return {"transport": "stdio", "command": command, "args": [str(a) for a in args], "env": env}
    if transport in ("http", "streamable_http", "sse"):
        url = (config.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            raise ConnectionError_("Enter the server's web address, starting with https://")
        headers = config.get("headers") or {}
        if not isinstance(headers, dict):
            raise ConnectionError_("Headers must be name: value pairs.")
        return {"transport": "sse" if transport == "sse" else "streamable_http", "url": url,
                "headers": {str(k): str(v) for k, v in headers.items()}}
    raise ConnectionError_("Transport must be stdio (a local command) or http (a web address).")


def add(name: str, config: Dict[str, Any]) -> Dict[str, Any]:
    clean = validate(name, config)
    servers = load()
    if name.strip().lower() in APPS:
        raise ConnectionError_("That name belongs to an app in the list above. Choose another name.")
    servers[name.strip().lower()] = clean
    _save(servers)
    from agentd.tools import sign_in

    sign_in.forget(name.strip().lower())  # a sign-in for the old address must never go to a new one
    return {"name": name.strip().lower(), **public_view(clean)}


def remove(name: str) -> bool:
    servers = load()
    if name not in servers:
        return False
    del servers[name]
    _save(servers)
    from agentd.tools import sign_in

    sign_in.forget(name)
    return True


def public_view(config: Dict[str, Any]) -> Dict[str, Any]:
    """Settings safe to show in the app: environment and header values are hidden."""
    shown = {k: v for k, v in config.items() if k not in ("env", "headers", "tools")}
    if config.get("env"):
        shown["env"] = sorted(config["env"])
    if config.get("headers"):
        shown["headers"] = sorted(config["headers"])
    return shown


def listing() -> List[Dict[str, Any]]:
    return [{"name": name, "label": APPS.get(config.get("app"), {}).get("label", name), **public_view(config)} for name, config in sorted(load().items())]


def connection(config: Dict[str, Any]) -> Dict[str, Any]:
    """The connection dict langchain-mcp-adapters expects."""
    if config["transport"] == "stdio":
        env = {**os.environ, **config.get("env", {})} if config.get("env") else None
        return {"transport": "stdio", "command": config["command"], "args": config.get("args", []), "env": env}
    return {"transport": config["transport"], "url": config["url"], "headers": config.get("headers") or None}
