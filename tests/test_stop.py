"""Stop, through a real server and connection: when the app hangs up, the agent's work ends too."""
import asyncio
import socket
import threading
import time

import httpx
import pytest
import uvicorn


@pytest.fixture
def server(monkeypatch):
    from agentd.server import app as module

    seen = {"started": threading.Event(), "ended": threading.Event(), "finished": False}

    async def work(task, on_event=None, gate=None, **kwargs):
        seen["started"].set()
        try:
            await asyncio.sleep(12)
            seen["finished"] = True
            return {"success": True, "final_answer": "too late"}
        except asyncio.CancelledError:
            seen["ended"].set()
            raise

    monkeypatch.setattr(module.workflow_service, "run_agent", work)
    monkeypatch.setattr(module.workflow_service, "run_team", work)
    for name in ("TELEGRAM_BOT_TOKEN", "DISCORD_BOT_TOKEN", "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"):
        monkeypatch.setenv(name, "")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(module.app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", seen
    running.should_exit = True
    thread.join(10)


@pytest.mark.parametrize("mode", ["agent", "team"])
def test_when_the_app_hangs_up_the_work_ends(server, mode):
    address, seen = server
    with pytest.raises(httpx.ReadTimeout):
        httpx.post(address + "/api/submit", json={"task": "Think for a long time about tea", "mode": mode, "run_id": "stop-" + mode}, timeout=2)
    assert seen["started"].is_set()
    assert seen["ended"].wait(5), "the agent kept working after Stop"
    assert not seen["finished"]
