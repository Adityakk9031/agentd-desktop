"""The real server, driven the way the app drives it (no model, no network).

The FastAPI app is started in a throwaway folder with chat channels
switched off, and the workflow replaced by a fake. Everything else is the
real code: routes, token check, automations, scheduler, run progress.
"""

import asyncio
import importlib
import sys
import time

import pytest
from fastapi.testclient import TestClient

OK_RESULT = {"final_answer": "All done", "failed": False, "issues": [], "journal": "1. [files] Reading a.txt"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    folder = tmp_path_factory.mktemp("server")
    patch = pytest.MonkeyPatch()
    patch.chdir(folder)
    # Empty (not missing) so the project's real .env cannot switch them back on
    for name in ("TELEGRAM_BOT_TOKEN", "DISCORD_BOT_TOKEN", "SLACK_APP_TOKEN", "AGENTD_API_TOKEN", "ALLOWED_ORIGINS"):
        patch.setenv(name, "")
    patch.setenv("AGENTD_MODEL_DEFAULT", "ollama:test-model")
    sys.modules.pop("agentd.server.app", None)
    module = importlib.import_module("agentd.server.app")

    calls = []

    async def fake_task(task):
        calls.append(("single", task))
        if "slow" in task:
            await asyncio.sleep(30)
        return dict(OK_RESULT)

    async def fake_team(task, on_event=None):
        calls.append(("team", task))
        if on_event:
            on_event({"type": "planning"})
            on_event({"type": "planned", "summary": task, "agents": [{"id": 1, "name": "A", "role": "r", "task": task, "tools": []}]})
            on_event({"type": "agent_done", "id": 1, "success": True, "error": None, "tools_used": [], "model": "x"})
        return {**OK_RESULT, "agents": [{"id": 1, "name": "A", "role": "r", "task": task, "success": True,
                                         "output": "report", "error": None, "tools_used": [], "model": "x"}]}

    async def fake_agent(task, on_event=None, gate=None, history=None):
        calls.append(("agent", task, len(history or [])))
        if "write" in task:  # the agent asks before changing something
            allowed = await gate.request("write", "Create file notes.txt", "hello")
            return {**OK_RESULT, "final_answer": "written" if allowed else "declined",
                    "actions": [{"tool": "write_file", "summary": "Writing notes.txt", "ok": allowed, "preview": ""}]}
        return await fake_task(task)

    async def fake_team_gated(task, on_event=None, gate=None):
        return await fake_team(task, on_event)

    patch.setattr(module.workflow_service, "run_agent", fake_agent)
    patch.setattr(module.workflow_service, "run_team", fake_team_gated)
    with TestClient(module.app, base_url="http://127.0.0.1:8000") as client:
        yield client, module, calls
    patch.undo()
    sys.modules.pop("agentd.server.app", None)


def test_app_page_and_health(server):
    client, _, _ = server
    assert client.get("/health").json() == {"status": "healthy"}
    page = client.get("/app/")
    assert page.status_code == 200 and "<title>agentd</title>" in page.text
    assert client.get("/app/app.js").status_code == 200 and client.get("/app/styles.css").status_code == 200
    assert client.get("/", follow_redirects=False).headers["location"] == "/app/"


def test_status_reports_models_and_counts(server):
    client, _, _ = server
    status = client.get("/api/status").json()
    assert status["version"] and status["channels"] == []
    assert any(m["model"] == "ollama:test-model" for m in status["models"])


def test_single_task_round_trip(server):
    client, _, calls = server
    reply = client.post("/api/submit", json={"task": "say hi"}).json()
    assert reply["final_answer"] == "All done" and reply["failed"] is False and reply["issues"] == []
    assert ("agent", "say hi", 0) in calls
    assert reply["journal"] == "1. [files] Reading a.txt"  # the app sends it back with follow-ups


def test_default_effort_in_the_chat_box_means_the_configured_one(server, monkeypatch):
    client, _, _ = server
    from agentd.models.config import current_effort

    module = sys.modules["agentd.server.app"]
    monkeypatch.setenv("AGENTD_EFFORT", "medium")
    seen = []

    async def run(task, **kwargs):
        seen.append(current_effort())
        return dict(OK_RESULT)

    monkeypatch.setattr(module.workflow_service, "run_agent", run)
    for effort in ("", "high"):
        client.post("/api/submit", json={"task": "hi", "effort": effort})
    assert seen == ["medium", "high"]


def test_an_instant_command_never_reaches_a_model(server, monkeypatch):
    client, _, calls = server
    from agentd.computer import instant

    async def run(text, in_front=True):
        return {"answer": "Scrolled down.", "ok": True, "kind": "scroll", "seconds": 0.1} if in_front and text == "scroll down" else None

    monkeypatch.setattr(instant, "run", run)
    reply = client.post("/api/submit", json={"task": "scroll down", "source": "bar"}).json()
    assert reply["final_answer"] == "Scrolled down." and reply["model"] == "instant"
    assert not any("scroll down" in str(c) for c in calls)
    client.post("/api/submit", json={"task": "scroll down"})  # in the chat window it is a message for the agent
    assert any("scroll down" in str(c) for c in calls)


def test_voice_routes_answer_plainly_before_voice_is_set_up(server, monkeypatch, tmp_path):
    client, _, _ = server
    monkeypatch.setenv("AGENTD_VOICE_DIR", str(tmp_path / "none"))
    assert client.get("/api/voice").json()["ready"] is False
    assert client.post("/api/voice/transcribe", content=bytes(32000)).status_code == 409
    assert client.post("/api/voice/transcribe", content=bytes(61 * 32000 + 40000)).status_code == 413
    assert client.post("/api/voice/prepare", json={"model": "../x"}).status_code == 400


def test_team_task_returns_agents_and_live_progress(server):
    client, _, calls = server
    reply = client.post("/api/submit", json={"task": "big job", "mode": "team", "run_id": "run-1"}).json()
    assert reply["agents"][0]["output"] == "report"
    events = client.get("/api/runs/run-1").json()["events"]
    assert [e["type"] for e in events] == ["planning", "planned", "agent_done"]
    assert client.get("/api/runs/unknown").json() == {"events": []}
    assert ("team", "big job") in calls


def test_apps_can_be_added_signed_in_and_removed(server, monkeypatch):
    client, _, _ = server
    from agentd.tools import connected, connections

    asked = []

    async def sign_in_to(name):
        asked.append(name)

    monkeypatch.setattr(connected, "sign_in_to", sign_in_to)
    page = client.get("/api/connections").json()
    assert page["servers"] == [] and {"notion", "todoist"} <= {a["id"] for a in page["apps"]}

    assert client.post("/api/connections/notion/sign-in").json() == {"ok": True}
    page = client.get("/api/connections").json()
    assert asked == ["notion"] and page["servers"][0]["label"] == "Notion" and page["servers"][0]["status"]["waiting"]
    assert "notion" not in {a["id"] for a in page["apps"]}
    assert client.delete("/api/connections/notion").json() == {"ok": True} and connections.load() == {}
    assert client.delete("/api/connections/notion").status_code == 404
    assert client.post("/api/connections/unknown/sign-in").status_code == 404

    client.post("/api/connections", json={"name": "broken", "transport": "stdio", "command": "no-such-program-here", "env": {"TOKEN": "s3cret"}})
    page = client.get("/api/connections?check=true")
    assert "was not found" in page.json()["servers"][0]["status"]["error"] and "s3cret" not in page.text
    assert client.put("/api/connections/broken/rule", json={"tool": "x", "rule": "off"}).json() == {"ok": True}
    assert client.put("/api/connections/broken/rule", json={"tool": "x", "rule": "maybe"}).status_code == 400
    client.delete("/api/connections/broken")


def test_automation_lifecycle_runs_through_the_scheduler(server):
    client, _, calls = server
    bad = client.post("/api/automations", json={"name": "", "task": "x"})
    assert bad.status_code == 400

    created = client.post("/api/automations", json={
        "name": "Brief", "task": "morning brief", "mode": "team", "kind": "interval", "every_minutes": 60,
        "model": "xai:grok-4.7"}).json()
    assert created["schedule"] == "Every hour" and created["model"] == "xai:grok-4.7" and created["running"] is False

    assert client.post(f"/api/automations/{created['id']}/run").status_code == 200
    for _ in range(50):  # the run happens in the background
        current = client.get("/api/automations").json()["automations"][0]
        if current["last_status"]:
            break
        time.sleep(0.1)
    assert current["last_status"] == "ok" and current["last_result"] == "All done"
    assert ("team", "morning brief") in calls

    paused = client.patch(f"/api/automations/{created['id']}", json={"enabled": False}).json()
    assert paused["enabled"] is False and paused["next_run_at"] is None
    assert client.delete(f"/api/automations/{created['id']}").json() == {"ok": True}
    assert client.get("/api/automations").json()["automations"] == []
    assert client.delete(f"/api/automations/{created['id']}").status_code == 404


def test_settings_reject_bad_input_without_calling_any_provider(server):
    client, _, _ = server
    assert client.post("/api/settings/models/list", json={"provider": "nope"}).status_code == 400
    assert client.post("/api/settings/key", json={"provider": "openai", "api_key": ""}).status_code == 400
    assert client.post("/api/settings/model", json={"provider": "nope", "model": "x"}).status_code == 400


def test_token_is_required_once_set(server, monkeypatch):
    client, module, _ = server
    monkeypatch.setattr(module, "API_TOKEN", "secret-token")
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer secret-token"}).status_code == 200
    assert client.get("/health").status_code == 200   # health and the page itself stay open
    assert client.get("/app/").status_code == 200


def test_conversation_history_reaches_the_agent(server):
    client, _, calls = server
    history = [{"role": "user", "content": "my name is Sam"}, {"role": "assistant", "content": "Hi Sam"}]
    client.post("/api/submit", json={"task": "what is my name", "history": history})
    assert ("agent", "what is my name", 2) in calls


def test_agent_question_waits_for_the_users_answer(server):
    """The run pauses on an approval, the app answers it, and the run continues."""
    import threading

    client, _, _ = server
    replies = {}

    def submit(run_id, decision_key):
        replies[decision_key] = client.post("/api/submit", json={"task": "write a note", "run_id": run_id}).json()

    for run_id, decision, expected in (("run-allow", "once", "written"), ("run-deny", "deny", "declined")):
        thread = threading.Thread(target=submit, args=(run_id, decision))
        thread.start()
        question = None
        for _ in range(100):
            events = client.get(f"/api/runs/{run_id}").json()["events"]
            question = next((e for e in events if e["type"] == "approval"), None)
            if question:
                break
            time.sleep(0.05)
        assert question and question["title"] == "Create file notes.txt"
        assert thread.is_alive(), "the run must wait for an answer"
        assert client.post(f"/api/runs/{run_id}/actions/{question['id']}", json={"decision": decision}).json() == {"ok": True}
        thread.join(timeout=10)
        assert replies[decision]["final_answer"] == expected
        assert client.post(f"/api/runs/{run_id}/actions/{question['id']}", json={"decision": "once"}).status_code == 404


def test_without_a_run_id_changing_actions_are_declined(server):
    client, _, _ = server
    reply = client.post("/api/submit", json={"task": "write a note"}).json()
    assert reply["final_answer"] == "declined"


def test_full_access_does_not_ask(server):
    client, _, _ = server
    reply = client.post("/api/submit", json={"task": "write a note", "run_id": "run-auto", "access": "auto"}).json()
    assert reply["final_answer"] == "written"
    assert not any(e["type"] == "approval" for e in client.get("/api/runs/run-auto").json()["events"])


def test_saying_something_to_a_finished_or_unknown_task_is_refused(server):
    client, _, _ = server
    client.post("/api/submit", json={"task": "say hi", "run_id": "done-run"})
    for run_id in ("done-run", "nobody"):  # the app then sends it as a new task
        assert client.post(f"/api/runs/{run_id}/say", json={"text": "and one more thing"}).status_code == 409


def test_music_and_reminders_are_done_at_once_while_a_task_runs(server, monkeypatch):
    client, app, _ = server
    from agentd.computer import instant
    from agentd.server import app as module

    said, ran = [], []

    class Busy:
        def say(self, text):
            said.append(text)
            return True

    async def run(text, in_front=True):
        ran.append(text)
        return {"answer": "Paused Spotify.", "ok": True, "kind": "playing", "seconds": 0.1}

    monkeypatch.setattr(instant, "run", run)
    monkeypatch.setitem(module.GATES, "busy-run", Busy())
    say = lambda text: client.post("/api/runs/busy-run/say", json={"text": text}).json()
    assert say("Pause the music") == {"ok": True, "answer": "Paused Spotify."}
    assert "Drink water" in say("Remind me in 20 minutes to drink water")["answer"]
    assert say("use the blue one instead") == {"ok": True} and say("open Notepad") == {"ok": True}  # these are for the task
    assert said == ["use the blue one instead", "open Notepad"] and ran == ["Pause the music"]


def test_linking_a_chat_account_from_the_app(server, monkeypatch):
    from agentd.channels.linking import Person

    client, module, _ = server
    apps = {a["id"]: a for a in client.get("/api/chat-apps").json()["apps"]}
    assert apps["slack"]["missing"][0] == "SLACK_APP_TOKEN" and not any(a["running"] for a in apps.values())
    assert client.post("/api/chat-apps/telegram/code").status_code == 404  # that bot is not running

    class Running:
        configured = True

    monkeypatch.setitem(module.channel_manager.channels, "telegram", Running())
    reply = client.post("/api/chat-apps/telegram/code").json()
    assert reply["minutes"] == 10
    assert module.channel_manager.links.use_code(Person("telegram", "42", "@me"), reply["code"])
    telegram = client.get("/api/chat-apps").json()["apps"][0]
    assert telegram["running"] and [p["id"] for p in telegram["people"]] == ["42"] and "code" not in telegram
    assert client.delete("/api/chat-apps/telegram/people/42").status_code == 200
    assert client.delete("/api/chat-apps/telegram/people/42").status_code == 404
    assert client.get("/api/chat-apps").json()["apps"][0]["people"] == []


def test_another_website_cannot_use_the_server(server):
    client, _, calls = server
    before = len(calls)
    evil = {"Origin": "https://evil.example"}
    asks = {**evil, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    replies = [client.options("/api/submit", headers=asks), client.get("/api/status", headers=evil),
               client.post("/api/submit", json={"task": "say hi"}, headers=evil),
               client.get("/api/status", headers={"Host": "evil.example"})]
    for reply in replies:
        assert reply.status_code == 403 and "access-control-allow-origin" not in reply.headers
    assert len(calls) == before
    mine = client.get("/api/status", headers={"Origin": "http://127.0.0.1:8000"})
    assert mine.status_code == 200
