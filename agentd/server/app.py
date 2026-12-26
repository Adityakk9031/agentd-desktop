"""agentd's server: the app's screens and everything they ask for."""

import asyncio
import hmac
import os
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, Any, Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from dotenv import load_dotenv

# Load environment variables first before importing agents/services
load_dotenv()
from agentd.safety.keys import load_keys  # noqa: E402

load_keys()  # API keys saved in the OS keychain (a key in .env or the environment wins)
load_keys(("TELEGRAM_BOT_TOKEN", "DISCORD_BOT_TOKEN"), blank_means_off=True)  # bots set up in the app

from agentd.models.client import AllModelsFailed
from agentd.server.origins import allowed_origins, refusal
from agentd.services.workflow_service import WorkflowService
from agentd.safety.audit_log import AuditLog

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# httpx logs every request URL at INFO. Telegram puts the bot token in the URL
# path, so INFO-level httpx logging would write the token to the log. Keep
# the HTTP client libraries at WARNING.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# Single source of truth for the app version
from agentd import __version__ as APP_VERSION  # noqa: E402

# Built at start-up, when the bot tokens are known
channel_manager: Optional["ChannelManager"] = None


async def _warm_up() -> None:
    """Load what the first message needs, so the user does not wait for it."""
    def load() -> None:
        from agentd.computer import apps
        from agentd.voice import voice

        try:
            import langchain.agents  # noqa: F401
            import agentd.computer.browser  # noqa: F401
            import agentd.computer.desktop  # noqa: F401
            import agentd.runtime.agent  # noqa: F401
            from agentd.models.config import load_models_config
            from agentd.models.factory import build_chat_model

            build_chat_model(load_models_config().chain("worker")[0])  # loads the provider's library; sends nothing
        except Exception as exc:  # no model chosen yet, or an optional part is missing
            logger.info(f"Not everything could be loaded ahead of time: {type(exc).__name__}")
        apps.installed()
        voice.warm()

    from agentd.tools.connected import connected_tools

    try:
        await asyncio.gather(asyncio.to_thread(load), connected_tools())
    except Exception as exc:
        logger.warning(f"Not every connected app could be started: {type(exc).__name__}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start configured chat channels (Telegram / Discord / Slack); stop on exit."""
    global channel_manager

    from agentd.channels import build_channel_manager
    channel_manager = build_channel_manager(workflow_service)
    await channel_manager.start_all()
    from agentd.channels.bots import look_up
    looking = asyncio.create_task(look_up(channel_manager))

    async def run_automation_task(task: str, mode: str, access: str = "ask"):
        from agentd.safety.gate import ActionGate

        # Nobody is watching a scheduled run: it may read and look things up, but
        # anything that would change the computer is declined and reported, unless
        # the automation lets the reviewer approve routine changes ("smart").
        gate = ActionGate(mode="smart" if access == "smart" else "ask", interactive=False, audit_log=audit_log, task=task)
        if mode == "team":
            return await workflow_service.run_team(task, gate=gate)
        return await workflow_service.run_agent(task, gate=gate)

    global scheduler
    scheduler = AutomationScheduler(automation_store, run_automation_task, to_phone=channel_manager.tell_linked)
    scheduler.start()
    warming = asyncio.create_task(_warm_up()) if API_TOKEN else None  # the desktop app: be ready before the first message
    active = list(channel_manager.channels.keys())
    logger.info(f"Chat channels active: {active or 'none (set TELEGRAM/DISCORD/SLACK tokens to enable)'}")

    yield

    looking.cancel()
    if warming is not None:
        warming.cancel()
    from agentd.tools.connected import close_all

    await close_all()
    await scheduler.stop()
    await channel_manager.stop_all()
    try:
        from agentd.computer.browser import close_browser

        await close_browser()
    except Exception:
        pass


# Initialize FastAPI app
app = FastAPI(
    title="agentd",
    description="Open-source agent runtime: bring your own model, connect any MCP tool, approve risky actions",
    version=APP_VERSION,
    lifespan=lifespan,
)

# API token: when AGENTD_API_TOKEN is set (the desktop app always sets a
# random one), every /api/ request must carry it. Other programs on the same
# computer then cannot drive the agent.
API_TOKEN = os.getenv("AGENTD_API_TOKEN", "")

# Other websites are refused (see origins.py). ALLOWED_ORIGINS (comma-separated)
# lets pages of your own in, for example a custom front end.
ALLOWED_ORIGINS = allowed_origins(os.getenv("ALLOWED_ORIGINS", ""), bool(API_TOKEN))

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(ALLOWED_ORIGINS),
    allow_credentials=bool(ALLOWED_ORIGINS) and "*" not in ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def fresh_screens(request: Request, call_next):
    """The app's screens are re-checked on every load, so an update is never hidden by a cached old file."""
    response = await call_next(request)
    if request.url.path.startswith("/app"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def require_api_token(request: Request, call_next):
    if API_TOKEN and request.url.path.startswith("/api/") and request.method != "OPTIONS":
        supplied = request.headers.get("authorization", "")
        if not hmac.compare_digest(supplied, f"Bearer {API_TOKEN}"):
            return JSONResponse({"detail": "Missing or invalid API token"}, status_code=401)
    return await call_next(request)


@app.middleware("http")  # added last, so it runs first
async def refuse_other_websites(request: Request, call_next):
    reason = refusal(request.url.path, request.headers, ALLOWED_ORIGINS, bool(API_TOKEN))
    if reason:
        return JSONResponse({"detail": reason}, status_code=403)
    return await call_next(request)


# The app's screens (also used by the desktop app) are served at /app
UI_DIR = Path(__file__).resolve().parent / "ui"
if UI_DIR.is_dir():
    app.mount("/app", StaticFiles(directory=str(UI_DIR), html=True), name="ui")

# Audit log backing GET /api/audit/stats
audit_log = AuditLog()

# Scheduled tasks; the scheduler itself starts with the app (see lifespan)
from agentd.services.automations import AutomationScheduler, AutomationStore  # noqa: E402

automation_store = AutomationStore()
scheduler: Optional[AutomationScheduler] = None

workflow_service = WorkflowService()

# Request/Response models
class TaskRequest(BaseModel):
    task: str
    mode: str = "agent"   # "agent" (one tool-using agent) or "team" (several agents)
    run_id: Optional[str] = None  # lets the app follow progress at /api/runs/{run_id}
    access: str = "ask"   # "ask": pause before changing anything; "smart": a reviewer approves routine actions; "auto": act without asking
    effort: Optional[str] = None  # "low" | "medium" | "high"; empty = AGENTD_EFFORT, else the model's own default
    history: Optional[list[Dict[str, str]]] = None  # earlier turns of this conversation
    source: str = "chat"  # "chat" (the main window) or "bar" (the floating bar and voice, over the user's other apps)
    spoken: bool = False  # the user said it aloud, so the answer is kept short enough to listen to


class SubmitResponse(BaseModel):
    final_answer: Optional[str] = None
    failed: bool = False
    issues: list[str] = []  # what went wrong on the way, in words
    agents: Optional[list[Dict[str, Any]]] = None
    actions: Optional[list[Dict[str, Any]]] = None
    model: Optional[str] = None
    usage: Optional[Dict[str, int]] = None  # the AI's tokens: calls, read, cached (part of read), written
    journal: Optional[str] = None  # the steps really taken; the app sends them back with follow-ups


@app.get("/api/status")
async def status():
    """What the app's header shows: version, models per role, active channels."""
    from agentd.doctor import run_checks
    from agentd.models.config import ModelConfigError, load_models_config

    try:
        config = load_models_config()
        checks = [c.__dict__ for c in run_checks(config)]
        source, error = config.source, None
    except ModelConfigError as exc:
        checks, source, error = [], "none", str(exc)
    return {
        "version": APP_VERSION,
        "models": checks,
        "models_source": source,
        "models_error": error,
        "channels": list(channel_manager.channels.keys()) if channel_manager else [],
    }


class ModelSettingRequest(BaseModel):
    provider: str
    model: str
    api_key: Optional[str] = None
    test: bool = True


@app.get("/api/settings/catalog")
async def model_catalog(refresh: bool = False):
    """Every provider with its latest models (no key needed to browse)."""
    from agentd.models.catalog import full_catalog
    from agentd.models.config import load_models_config

    providers = await asyncio.to_thread(full_catalog, refresh)
    chain = load_models_config().chain("worker")
    return {"providers": providers, "current": chain[0].id if chain else None}


class ModelListRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None


@app.post("/api/settings/models/list")
async def list_provider_models(request: ModelListRequest):
    """Fetch the models this key can use, straight from the provider."""
    from agentd.models.catalog import list_models
    from agentd.models.config import ModelConfigError

    try:
        models = await asyncio.to_thread(list_models, request.provider, request.api_key)
    except ModelConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"models": models}


class ProviderKeyRequest(BaseModel):
    provider: str
    api_key: str


@app.post("/api/settings/key")
async def set_provider_key(request: ProviderKeyRequest):
    """Check a key with the provider, store it if accepted, and return its models."""
    from agentd.models.config import ModelConfigError
    from agentd.models.settings import save_provider_key

    try:
        return await asyncio.to_thread(save_provider_key, request.provider, request.api_key)
    except ModelConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/settings/model")
async def set_model(request: ModelSettingRequest):
    """Test a model and, if it answers, make it the default. The key is stored, never returned."""
    from agentd.models.config import ModelConfigError
    from agentd.models.settings import save_model_setting

    try:
        return await asyncio.to_thread(
            save_model_setting, request.provider, request.model, request.api_key, None,
            **({} if request.test else {"test": False}),
        )
    except ModelConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/", include_in_schema=False)
async def home():
    if UI_DIR.is_dir():
        return RedirectResponse("/app/")
    return await root()


@app.get("/api")
async def root():
    """Root endpoint with API information."""
    return {
        "name": "agentd",
        "version": APP_VERSION,
        "endpoints": {
            "/api/submit": "Run a task with the agent (mode=agent) or a team of agents (mode=team)"
        }
    }


# Progress of runs in flight, so the app can show the agent working live
RUNS: Dict[str, list] = {}
# Approval gates of runs in flight: the app answers the agent's questions here
GATES: Dict[str, Any] = {}


def _track_run(run_id: Optional[str]) -> list:
    events: list = []
    if run_id:
        RUNS[str(run_id)[:64]] = events
        while len(RUNS) > 50:  # keep only recent runs
            GATES.pop(next(iter(RUNS)), None)
            RUNS.pop(next(iter(RUNS)))
    return events


class AccessChange(BaseModel):
    access: str  # "ask" | "smart" | "auto"


@app.post("/api/runs/{run_id}/access")
async def change_access(run_id: str, request: AccessChange):
    """Change how much the agent may do alone while it is working. Applies from its next action."""
    gate = GATES.get(run_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="That task is not running")
    if request.access not in ("ask", "smart", "auto"):
        raise HTTPException(status_code=400, detail="access must be 'ask', 'smart' or 'auto'")
    gate.mode = request.access
    return {"ok": True, "access": gate.mode}


class LoginRequest(BaseModel):
    site: str
    username: str
    password: str


@app.get("/api/vault")
async def list_logins():
    """Saved logins, without passwords."""
    from agentd.safety.vault import Vault, VaultError

    try:
        return {"logins": Vault().list()}
    except VaultError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/vault")
async def save_login(request: LoginRequest):
    from agentd.safety.vault import Vault, VaultError

    try:
        return Vault().add(request.site, request.username, request.password)
    except VaultError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/vault/{login_id}")
async def delete_login(login_id: str):
    from agentd.safety.vault import Vault

    if not Vault().delete(login_id):
        raise HTTPException(status_code=404, detail="Login not found")
    return {"ok": True}


RESTART_EXIT_CODE = 75  # the desktop app relaunches when the runtime exits with this


@app.get("/api/update")
async def update_check(force: bool = False):
    """Is a newer release of this app on GitHub?"""
    from agentd import updates

    return await asyncio.to_thread(updates.check, force)


@app.post("/api/update/install")
async def update_install():
    """Install the newest release (only when the person presses Update), then restart."""
    from agentd import updates

    info = await asyncio.to_thread(updates.check, True)
    result = await asyncio.to_thread(updates.install, info)
    if result.get("restart"):
        async def restart_soon():
            await asyncio.sleep(1.5)  # let this answer reach the app first
            logger.info("Restarting to finish the update")
            os._exit(RESTART_EXIT_CODE)

        asyncio.get_running_loop().create_task(restart_soon())
    return result


class ConnectionRequest(BaseModel):
    name: str
    transport: str            # "stdio" | "http" | "sse"
    command: Optional[str] = None
    args: Optional[list[str]] = None
    env: Optional[Dict[str, str]] = None
    url: Optional[str] = None
    headers: Optional[Dict[str, str]] = None


CHAT_APPS = (("telegram", "Telegram", ("TELEGRAM_BOT_TOKEN",)), ("discord", "Discord", ("DISCORD_BOT_TOKEN",)),
             ("slack", "Slack", ("SLACK_APP_TOKEN", "SLACK_BOT_TOKEN")))


@app.get("/api/chat-apps")
async def list_chat_apps():
    """The chat bots: which are running, what the others still need, and who is linked to each."""
    running = channel_manager.channels if channel_manager else {}
    return {"apps": [{
        "id": name, "name": label, "running": name in running and running[name].configured,
        "missing": [variable for variable in variables if not os.getenv(variable)],
        "bot": getattr(getattr(running.get(name), "about", None), "name", ""),
        "url": getattr(getattr(running.get(name), "about", None), "url", ""),
        "problem": getattr(running.get(name), "problem", ""),
        "people": channel_manager.links.people(name) if channel_manager else [],
    } for name, label, variables in CHAT_APPS]}


class BotToken(BaseModel):
    token: str


@app.post("/api/chat-apps/{name}/token")
async def connect_bot(name: str, request: BotToken):
    """Check a bot's token, start the bot and keep the token in the keychain. The token is never sent back."""
    from agentd.channels import bots

    if channel_manager is None:
        raise HTTPException(status_code=503, detail="agentd is still starting. Try again in a moment.")
    try:
        about = await bots.connect(channel_manager, name, request.token)
    except bots.BotError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"bot": about.name, "url": about.url}


@app.delete("/api/chat-apps/{name}/token")
async def disconnect_bot(name: str):
    """Stop a bot and forget its token and everybody linked to it."""
    from agentd.channels import bots

    if channel_manager is None:
        raise HTTPException(status_code=503, detail="agentd is still starting. Try again in a moment.")
    try:
        await bots.disconnect(channel_manager, name)
    except bots.BotError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


@app.post("/api/chat-apps/{name}/code")
async def new_link_code(name: str):
    """A one-time code. Whoever sends it to this bot in the next minutes is linked to it."""
    from agentd.channels.linking import CODE_MINUTES

    if channel_manager is None or name not in channel_manager.channels:
        raise HTTPException(status_code=404, detail="That bot is not running")
    return {"code": channel_manager.links.new_code(name), "minutes": CODE_MINUTES}


@app.delete("/api/chat-apps/{name}/people/{person_id}")
async def unlink_person(name: str, person_id: str):
    """The bot stops obeying this person, and what they started stops."""
    if channel_manager is None or not channel_manager.unlink(name, person_id):
        raise HTTPException(status_code=404, detail="Nobody with that id is linked")
    return {"ok": True}


_signing_in: Dict[str, asyncio.Task] = {}


@app.get("/api/connections")
async def list_connections(check: bool = False):
    """The connected apps (secrets hidden), how each is doing, and the apps that can be added with one click.

    check: connect what is not connected and try again what failed."""
    from agentd.tools import connections
    from agentd.tools.connected import STATUS, connected_tools

    if check:
        await connected_tools(retry=True)
    servers = connections.listing()
    there = {s["name"] for s in servers}
    return {"servers": [{**s, "status": STATUS.get(s["name"])} for s in servers],
            "apps": [{"id": name, "label": app["label"], "about": app["about"]} for name, app in connections.APPS.items() if name not in there]}


@app.post("/api/connections")
async def add_connection(request: ConnectionRequest):
    from agentd.tools import connections

    try:
        return connections.add(request.name, request.model_dump(exclude={"name"}, exclude_none=True))
    except connections.ConnectionError_ as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connections/{name}/sign-in")
async def sign_in_connection(name: str):
    """Open the app's sign-in page in the browser. How it goes is in /api/connections."""
    from agentd.tools import connected, connections

    if name in connections.APPS and name not in connections.load():
        connections.add_app(name)
    if connections.load().get(name, {}).get("transport") in (None, "stdio"):
        raise HTTPException(status_code=404, detail="No app with that name")
    before = _signing_in.pop(name, None)
    if before is not None:
        before.cancel()
    connected.STATUS[name] = {"ok": False, "waiting": True}
    _signing_in[name] = asyncio.create_task(connected.sign_in_to(name))
    return {"ok": True}


class ToolRule(BaseModel):
    tool: str
    rule: str


@app.put("/api/connections/{name}/rule")
async def set_tool_rule(name: str, request: ToolRule):
    """Whether one tool of an app runs on its own, asks first or is never used."""
    from agentd.tools import connections
    from agentd.tools.connected import connected_tools

    try:
        connections.set_rule(name, request.tool, request.rule)
    except connections.ConnectionError_ as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await connected_tools()
    return {"ok": True}


@app.delete("/api/connections/{name}")
async def remove_connection(name: str):
    from agentd.tools import connected, connections

    task = _signing_in.pop(name, None)
    if task is not None:
        task.cancel()
    await connected.disconnect(name)
    if not connections.remove(name):
        raise HTTPException(status_code=404, detail="No connection with that name")
    return {"ok": True}


class ActionDecision(BaseModel):
    decision: str  # "once" | "always" | "deny"


@app.post("/api/runs/{run_id}/actions/{action_id}")
async def answer_action(run_id: str, action_id: str, request: ActionDecision):
    """Allow or deny something the agent asked to do. The run continues at once."""
    gate = GATES.get(run_id)
    if gate is None or not gate.resolve(action_id, request.decision):
        raise HTTPException(status_code=404, detail="That question is no longer waiting for an answer")
    return {"ok": True}


class Said(BaseModel):
    text: str


@app.post("/api/runs/{run_id}/say")
async def say_to_run(run_id: str, request: Said):
    """Say something to the agent while it works: a correction, an addition or a question."""
    gate = GATES.get(run_id)
    if gate is not None:
        done = await _meanwhile(request.text)
        if done:
            return {"ok": True, "answer": done}
    if gate is None or not gate.say(request.text):
        raise HTTPException(status_code=409, detail="That task can no longer take in something new")
    return {"ok": True}


@app.get("/api/runs/{run_id}")
async def run_progress(run_id: str):
    """Progress events of a team run (planning, agents starting and finishing)."""
    return {"events": RUNS.get(run_id, [])}


class AutomationRequest(BaseModel):
    name: str
    task: str
    mode: str = "single"
    kind: str = "daily"  # "once" | "daily" | "interval" | "event"
    at: str = ""  # once only: 2026-12-31T18:00
    between: str = ""  # interval only: "08:00-22:00"
    event: str = ""  # event only: "folder" | "app" | "start"
    watch: str = ""  # event only: the folder, or the app's name
    reminder: bool = False  # only tell the text; no agent runs
    notify: str = "always"  # "always" | "news": only when there is something new | "never"
    until_found: bool = False  # with "news": stop after the first time
    phone: bool = False  # also send it to the linked chat accounts
    every_minutes: int = 60
    daily_time: str = "09:00"
    model: str = ""  # "provider:model"; empty = same model as the chat
    weekdays: list[int] = []  # daily only: 0=Mon..6=Sun; empty = every day
    effort: str = ""  # "low" | "medium" | "high"; empty = the model's default
    access: str = "ask"  # "ask": changes are declined; "smart": a reviewer approves routine changes


class AutomationToggle(BaseModel):
    enabled: bool


def _automation_json(a) -> Dict[str, Any]:
    data = a.as_dict()
    data["running"] = bool(scheduler and a.id in scheduler.running)
    return data


@app.get("/api/automations")
async def list_automations():
    return {"automations": [_automation_json(a) for a in automation_store.list()]}


@app.post("/api/automations")
async def create_automation(request: AutomationRequest):
    from agentd.services.automations import AutomationError

    try:
        return _automation_json(automation_store.create(**request.model_dump()))
    except AutomationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.patch("/api/automations/{automation_id}")
async def toggle_automation(automation_id: str, request: AutomationToggle):
    from agentd.services.automations import AutomationError

    try:
        automation = automation_store.set_enabled(automation_id, request.enabled)
    except AutomationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if automation is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    return _automation_json(automation)


@app.put("/api/automations/{automation_id}")
async def change_automation(automation_id: str, request: AutomationRequest):
    from agentd.services.automations import AutomationError

    try:
        automation = automation_store.update(automation_id, **request.model_dump())
    except AutomationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if automation is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    return _automation_json(automation)


@app.get("/api/automations/{automation_id}/runs")
async def automation_runs(automation_id: str):
    """Its last runs, newest first."""
    return {"runs": automation_store.runs(automation_id)}


class UsageLimit(BaseModel):
    limit: int  # tokens a day at which automations stop; 0 = no limit


@app.get("/api/usage")
async def usage():
    """The AI's tokens today, this month and by model, and the limit for automations."""
    from agentd.models.usage import summary

    return summary()


@app.put("/api/usage")
async def set_usage_limit(request: UsageLimit):
    from agentd.models.usage import set_limit, summary

    set_limit(request.limit)
    return summary()


@app.post("/api/notices/take")
async def take_notices():
    """What automations have to tell and nobody was shown yet. Each is given out once: the desktop app shows it."""
    return {"notices": automation_store.take_notices()}


@app.delete("/api/automations/{automation_id}")
async def delete_automation(automation_id: str):
    if not automation_store.delete(automation_id):
        raise HTTPException(status_code=404, detail="Automation not found")
    return {"ok": True}


@app.post("/api/automations/{automation_id}/run")
async def run_automation(automation_id: str):
    """Start the automation now, in the background."""
    if automation_store.get(automation_id) is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    if scheduler is None:
        raise HTTPException(status_code=503, detail="Scheduler not running")
    scheduler.launch(automation_id, by_hand=True)
    return _automation_json(automation_store.get(automation_id))


async def _meanwhile(text: str) -> str:
    """"Pause the music" or "remind me in 5 minutes", said while a task runs: done at once, and the task goes on undisturbed."""
    from agentd.computer import instant
    from agentd.services.reminders import set_reminder

    if not instant.enabled():
        return ""
    reminder = await asyncio.to_thread(set_reminder, text, automation_store)
    command = None if reminder else instant.match(text, in_front=False)
    if reminder or command is None or command.kind not in ("playing", "media"):
        return reminder or ""
    done = await instant.run(text, in_front=False)
    return done["answer"] if done else ""


async def _instant(request: TaskRequest) -> Optional[SubmitResponse]:
    """Plain requests ("open Notepad", "scroll down") are done at once, without a model."""
    from agentd.computer import instant
    from agentd.runtime.agent import Agent

    from agentd.services.reminders import set_reminder

    reminder = await asyncio.to_thread(set_reminder, request.task, automation_store) if instant.enabled() else None
    done = {"answer": reminder, "ok": True, "kind": "reminder"} if reminder else await instant.run(request.task, in_front=request.source == "bar")
    if done is None:
        return None
    audit_log.log(node="instant", event=f"{done['kind']}: {request.task}"[:500], value=done["answer"][:200],
                  outcome="done" if done["ok"] else "failed")
    action = {"id": "instant", "tool": "instant", "summary": done["answer"], "ok": done["ok"], "preview": "", "args": {}}
    return SubmitResponse(**Agent._result(done["answer"], [action], [], "instant"))


# ------------------------------------------------------------------ voice

class VoiceSetup(BaseModel):
    model: str = "base"  # "base" (78 MB, quick) or "small" (250 MB, better with accents and Hindi)


@app.get("/api/voice")
async def voice_status():
    """Whether speech to text is ready, and how far a download has got."""
    from agentd.voice import voice

    return voice.status()


@app.post("/api/voice/prepare")
async def voice_prepare(request: VoiceSetup):
    """Download a speech model (once). Speech is then turned into text on this computer."""
    from agentd.voice import VoiceError, voice

    try:
        voice.prepare(request.model)
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return voice.status()


@app.post("/api/voice/warm")
async def voice_warm():
    """The microphone was switched on: get the speech model ready while the user talks."""
    from agentd.voice import voice

    threading.Thread(target=voice.warm, name="agentd-voice-warm", daemon=True).start()
    return {"ok": True}


@app.post("/api/voice/transcribe")
async def voice_transcribe(request: Request, language: str = "", commands: bool = False):
    """Text for 16 kHz mono 16-bit sound sent as the request body. The sound is not kept.
    commands: from the voice bar, where a misheard name or plain command is put right."""
    from agentd.voice import MAX_SECONDS, RATE, VoiceError, voice

    sound = bytearray()
    async for chunk in request.stream():
        sound += chunk
        if len(sound) > (MAX_SECONDS + 1) * RATE * 2:
            raise HTTPException(status_code=413, detail="That was too long. Speak for up to a minute at a time.")
    try:
        heard = await asyncio.to_thread(voice.transcribe, bytes(sound), language)
        from agentd.computer.instant import heard_as, is_complete

        if commands:
            heard = {**heard, "text": heard_as(heard["text"])}
        return {**heard, "instant": is_complete(heard["text"])}
    except VoiceError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        logger.error(f"Speech to text failed: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=500, detail="Could not turn that into text. Try again.")


async def _hung_up(request: Request) -> None:
    """Returns once the app has closed the connection. (request.is_disconnected() never says so behind the
    @app.middleware functions above: it only peeks, and they need longer than a peek to pass the message on.)"""
    while (await request.receive()).get("type") != "http.disconnect":
        pass


@app.post("/api/submit", response_model=SubmitResponse)
async def submit_task(request: TaskRequest, http_request: Request):
    """Run a task and answer when it is done. Progress is at /api/runs/{run_id} meanwhile."""
    try:
        logger.info(f"Task ({request.mode}): '{request.task[:120]}'")
        if request.mode != "team":
            done = await _instant(request)
            if done is not None:
                return done
        from agentd.models.usage import count_task

        used = count_task()  # the run started below adds to it
        # Stop means stop: when the app cancels the request, the run is cancelled.
        from agentd.models.config import reset_effort, set_effort
        from agentd.safety.gate import ActionGate

        # The run's tasks copy this setting when they are created just below
        effort_token = set_effort(request.effort) if request.effort else None  # empty: AGENTD_EFFORT decides
        events = _track_run(request.run_id)
        # Without a run id nobody can answer a question, so changing actions are declined
        gate = ActionGate(mode=request.access, on_event=events.append, interactive=bool(request.run_id), audit_log=audit_log)
        if request.run_id:
            GATES[str(request.run_id)[:64]] = gate
        if request.mode == "team":
            run = asyncio.create_task(workflow_service.run_team(request.task, on_event=events.append, gate=gate))
        else:
            run = asyncio.create_task(workflow_service.run_agent(
                request.task, on_event=events.append, gate=gate, history=request.history,
                **({"spoken": True} if request.spoken else {})))
        if effort_token is not None:
            reset_effort(effort_token)  # the run's own task keeps its copy
        gone = asyncio.create_task(_hung_up(http_request))
        try:
            await asyncio.wait({run, gone}, return_when=asyncio.FIRST_COMPLETED)
            if not run.done():
                logger.warning("Task stopped by the user")
                raise HTTPException(status_code=499, detail="Stopped")
            result = run.result()
        finally:
            gone.cancel()
            if not run.done():  # stopped, or the server is closing
                gate.cancel_all()
                run.cancel()

        result = {**result, "usage": used}
        return SubmitResponse(**{name: result[name] for name in SubmitResponse.model_fields if result.get(name) is not None})

    except HTTPException:
        raise
    except asyncio.CancelledError:
        raise
    except AllModelsFailed as e:
        raise HTTPException(status_code=502, detail="I could not finish this. " + " | ".join(e.errors))
    except Exception as e:
        logger.error(f"Task submission failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Task submission failed: {str(e)}")



@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=port)  # this computer only
