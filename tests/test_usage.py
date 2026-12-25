"""What the AI costs is counted at one place, shown for each task, and limited for automations."""

import asyncio
import json
from datetime import datetime, timedelta

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agentd.models import usage
from agentd.services.automations import AutomationScheduler, AutomationStore

CALL = {"input_tokens": 1000, "output_tokens": 50, "total_tokens": 1050, "input_token_details": {"cache_read": 800}}


def model(name="anthropic:test", n=5):
    return GenericFakeChatModel(messages=iter([AIMessage("hi", usage_metadata=CALL) for _ in range(n)]), callbacks=[usage.Counter(name)])


@pytest.mark.asyncio
async def test_a_task_counts_its_own_calls_also_in_what_it_starts():
    async def work(calls):
        used = usage.count_task()
        m = model()
        await asyncio.gather(*(asyncio.create_task(m.ainvoke("x")) for _ in range(calls)))
        return used

    one, two = await asyncio.gather(work(1), work(3))  # two tasks at the same time
    assert one == {"calls": 1, "read": 1000, "cached": 800, "written": 50} and two["calls"] == 3 and two["read"] == 3000
    assert usage.today() == 4 * 1050 and usage.summary()["models"] == {"anthropic:test": 4200}


def test_only_numbers_are_kept_and_a_damaged_file_is_no_problem():
    model().invoke("my secret question")
    assert "secret" not in usage.store_path().read_text(encoding="utf-8")
    usage.store_path().write_text("{broken", encoding="utf-8")
    assert usage.today() == 0
    model().invoke("x")
    assert usage.today() == 1050


def test_old_days_go():
    days = {f"{datetime(2020, 1, 1) + timedelta(days=i):%Y-%m-%d}": {} for i in range(100)}
    usage.store_path().write_text(json.dumps({"days": days, "limit": 7}), encoding="utf-8")
    usage.record("m", CALL)
    kept = json.loads(usage.store_path().read_text(encoding="utf-8"))
    assert len(kept["days"]) == usage.KEEP_DAYS and kept["limit"] == 7


def test_the_limit_can_be_set_and_the_environment_wins(monkeypatch):
    assert usage.limit() == usage.DEFAULT_LIMIT and not usage.over_limit()
    usage.set_limit(1000)
    usage.record("m", CALL)
    assert usage.over_limit()
    usage.set_limit(0)
    assert not usage.over_limit()  # no limit
    monkeypatch.setenv("AGENTD_DAILY_LIMIT", "10")
    assert usage.over_limit() and usage.summary()["fixed"]


def test_every_model_that_is_built_is_counted(monkeypatch):
    from agentd.models.config import parse_spec
    from agentd.models.factory import build_chat_model

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    built = build_chat_model(parse_spec("anthropic:claude-sonnet-5-6"))
    assert any(isinstance(c, usage.Counter) and c.model == "anthropic:claude-sonnet-5-6" for c in built.callbacks)


@pytest.mark.asyncio
async def test_automations_stop_at_the_limit_but_reminders_and_your_own_click_go_on(tmp_path):
    store, asked = AutomationStore(db_path=str(tmp_path / "a.db")), []

    async def run(task, mode, access="ask"):
        asked.append(task)
        return {"final_answer": "done"}

    s = AutomationScheduler(store, run)
    usage.set_limit(1000)
    usage.record("m", CALL)
    at = (datetime.now() + timedelta(hours=1)).isoformat(timespec="minutes")
    daily, once = store.create("News", "Read"), store.create("Once", "Look", kind="once", at=at)
    water = store.create("Water", "Drink", kind="interval", reminder=True)
    assert (await s.run_now(daily.id)).last_status == "skipped" and not asked
    later = await s.run_now(once.id)
    tomorrow = f"{datetime.now() + timedelta(days=1):%Y-%m-%d}T00:05:00"
    assert later.enabled and later.next_run_at == tomorrow  # still to be done; also right late in the evening
    assert [n["title"] for n in store.take_notices()] == ["Automations are paused for today"]  # said once
    assert (await s.run_now(water.id)).last_status == "ok"
    assert (await s.run_now(daily.id, by_hand=True)).last_status == "ok" and asked == ["Read"]
