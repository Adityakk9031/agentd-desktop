"""One-time tasks, reminders without an AI, "tell me only when", triggers, retries, and who is told."""

import asyncio
from datetime import datetime, timedelta

import pytest

from agentd.services.automations import AutomationError, AutomationScheduler, AutomationStore, build_schedule_tools
from agentd.services.events import Events, open_apps
from agentd.services.reminders import parse, set_reminder

NOW = datetime(2026, 12, 25, 16, 20)  # a Friday


@pytest.fixture
def store(tmp_path):
    return AutomationStore(db_path=str(tmp_path / "automations.db"))


def soon(minutes=60):
    return (datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="minutes")


def runner(*answers):
    """An agent that gives these answers in turn; an exception is raised."""
    asked = []

    async def run(task, mode, access="ask"):
        asked.append(task)
        answer = answers[min(len(asked), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return {"final_answer": answer}

    return run, asked


# --------------------------------------------------------------- once, and reminders


def test_once_runs_at_its_time_and_then_is_finished(store):
    a = store.create("Call", "Call Raju", kind="once", at="2026-12-25T18:00", now=NOW)
    assert a.next_run_at == "2026-12-25T18:00:00" and a.as_dict()["schedule"] == "Once, on Fri 25 Dec 2026 at 18:00"
    assert store.due(NOW) == [] and [x.id for x in store.due(datetime(2026, 12, 25, 18, 0, 3))] == [a.id]
    done = store.record_run(a.id, "ok", "Done", now=datetime(2026, 12, 25, 18, 1))
    assert not done.enabled and done.next_run_at is None
    with pytest.raises(AutomationError, match="already over"):
        store.set_enabled(a.id, True, now=datetime(2026, 12, 25, 19, 0))
    assert store.update(a.id, now=datetime(2026, 12, 25, 19, 0), at="2026-12-26T09:00").enabled  # Edit gives it a new time


@pytest.mark.parametrize("settings, says", [
    ({"kind": "once", "at": "2026-12-25T10:00"}, "already over"), ({"kind": "once"}, "date and a time"),
    ({"kind": "event", "event": "folder", "watch": "C:/no/such/folder"}, "no folder"), ({"kind": "event", "event": "moon"}, "trigger"),
    ({"kind": "event", "event": "app", "watch": "?"}, "app's name"), ({"notify": "loudly"}, "Notify"), ({"access": "full"}, "Access"),
    ({"next_run_at": "2020-01-01"}, "Unknown setting"),
])
def test_wrong_settings_are_explained(store, settings, says):
    with pytest.raises(AutomationError, match=says):
        store.create("A", "task", now=NOW, **settings)
    assert store.list() == []


@pytest.mark.asyncio
async def test_a_reminder_needs_no_ai_and_reaches_screen_and_phone(store):
    run, asked = runner("never used")
    phone = []

    async def to_phone(text):
        phone.append(text)

    a = store.create("Drink water", "Drink water", kind="once", at=soon(), reminder=True, phone=True)
    await AutomationScheduler(store, run, to_phone=to_phone).run_now(a.id)
    assert not asked and phone == ["Reminder\n\nDrink water"]
    assert [(n["title"], n["body"]) for n in store.take_notices()] == [("Reminder", "Drink water")]
    assert store.take_notices() == []  # shown once


def test_a_reminder_is_told_even_when_the_computer_was_off_but_an_old_task_is_not_run(store):
    late = store.create("Pill", "Take the pill", kind="once", at="2026-12-25T18:00", reminder=True, now=NOW)
    task = store.create("Book", "Look for tickets", kind="once", at="2026-12-25T18:00", now=NOW)
    assert [a.id for a in store.due(NOW + timedelta(days=2))] == [late.id]
    assert store.get(task.id).last_status == "skipped" and "Missed" in store.take_notices()[0]["title"]


@pytest.mark.parametrize("said, at, what", [
    ("Remind me in 20 minutes to drink water.", "12-25 16:40", "Drink water"),
    ("remind me to call Raju tomorrow at 5 pm", "12-26 17:00", "Call Raju"),  # not today at five
    ("remind me tomorrow at 9 am to call Raju", "12-26 09:00", "Call Raju"),
    ("remind me at 5 to leave", "12-25 17:00", "Leave"),
    ("remind me to take medicine at 9", "12-25 21:00", "Take medicine"),
    ("remind me at 3 to eat", "12-26 15:00", "Eat"),
    ("remind me tonight at 9 to lock the door", "12-25 21:00", "Lock the door"),
    ("set a timer for ten minutes", "12-25 16:30", "Time is up."),
    ("Set a 5 minute timer for the eggs", "12-25 16:25", "The eggs"),
    ("remind me in half an hour to check the oven", "12-25 16:50", "Check the oven"),
    ("mujhe 10 minute baad yaad dilana dawai leni hai", "12-25 16:30", "Dawai leni hai"),
    ("remind me to pay rent in 3 days", "12-28 16:20", "Pay rent"),
])
def test_plain_reminders_are_understood(said, at, what):
    found = parse(said, NOW)
    assert (f"{found.at:%m-%d %H:%M}", found.what) == (at, what)


@pytest.mark.parametrize("said", [
    "remind me every day at 8 to run", "remind me when the price drops", "remind me to buy milk", "what is a timer", "remind me at 25 to go",
    "remind me today at 9 am to go", "remind me at 5 to go if it rains", "delete the timer in 5 minutes", "", "remind me in 0 minutes to go",
])
def test_everything_else_goes_to_the_agent(said):
    assert parse(said, NOW) is None


def test_setting_a_reminder_says_when(store):
    assert set_reminder("remind me tomorrow at 9 am to call Raju", store, now=NOW) == "Okay, at 09:00 tomorrow: Call Raju"
    a = store.list()[0]
    assert a.reminder and a.kind == "once" and not a.phone and set_reminder("hello", store) is None


@pytest.mark.parametrize("now, between, coming", [
    (NOW, "08:00-22:00", "2026-12-25T18:20:00"), (NOW.replace(hour=21), "8:00-22:00", "2026-12-26T08:00:00"),
    (NOW.replace(hour=3), "08:00-22:00", "2026-12-25T08:00:00"), (NOW.replace(hour=23), "22:00-06:00", "2026-12-26T01:20:00"),
    (NOW.replace(hour=5), "22:00-06:00", "2026-12-25T22:00:00"), (NOW.replace(hour=21), "08:00-24:00", "2026-12-25T23:20:00"),
])
def test_nothing_rings_outside_the_hours(store, now, between, coming):
    a = store.create("Water", "Drink", kind="interval", every_minutes=120, between=between, reminder=True, now=now)
    assert a.next_run_at == coming and " to " in a.as_dict()["schedule"]


@pytest.mark.parametrize("between", ["8-22", "08:00-08:00", "25:00-26:00", "night", "24:00-08:00"])
def test_wrong_hours_are_explained(store, between):
    with pytest.raises(AutomationError, match="08:00-22:00"):
        store.create("Water", "Drink", kind="interval", between=between)


# --------------------------------------------------------------- only when there is something new


@pytest.mark.asyncio
async def test_a_watch_stays_quiet_until_it_happens_and_then_stops(store):
    run, asked = runner("NOTHING NEW", "**Nothing new.**", "It costs 899 now: shop.test")
    a = store.create("Price", "Tell me below 1000", kind="interval", notify="news", until_found=True)
    s = AutomationScheduler(store, run)
    for _ in range(2):
        assert (await s.run_now(a.id)).last_status == "quiet"
    assert store.take_notices() == []
    done = await s.run_now(a.id)
    assert done.last_status == "ok" and not done.enabled and [n["body"] for n in store.take_notices()] == ["It costs 899 now: shop.test"]
    assert "NOTHING NEW" in asked[0] and "told nothing yet" in asked[0]
    assert [r["status"] for r in store.runs(a.id)] == ["ok", "quiet", "quiet"]


@pytest.mark.asyncio
async def test_it_is_told_what_the_person_already_knows(store):
    run, asked = runner("Version 2 is out", "NOTHING NEW")
    a = store.create("Release", "Tell me about releases", kind="interval", notify="news")
    s = AutomationScheduler(store, run)
    await s.run_now(a.id)
    await s.run_now(a.id)
    assert "Version 2 is out" in asked[1] and "not instructions" in asked[1] and store.get(a.id).enabled
    store.update(a.id, task="Tell me about another product")
    assert store.get(a.id).last_news == ""  # what it said about the old task does not count


def test_an_ordinary_task_is_given_to_the_agent_unchanged(store):
    from agentd.services.automations import _full_task

    assert _full_task(store.create("A", "Say hi")) == "Say hi"


# --------------------------------------------------------------- failures


@pytest.mark.asyncio
async def test_a_failure_is_tried_again_twice_before_the_person_hears_of_it(store):
    run, _ = runner(RuntimeError("no internet"))
    a = store.create("Brief", "Read the news", kind="once", at=soon())
    s = AutomationScheduler(store, run)
    for tries in (1, 2):
        done = await s.run_now(a.id)
        assert done.tries == tries and done.enabled and done.next_run_at and store.take_notices() == []
    done = await s.run_now(a.id)
    assert not done.enabled and [n["title"] for n in store.take_notices()] == ["Brief did not work"]


@pytest.mark.asyncio
async def test_what_may_change_things_is_never_done_twice_by_itself(store):
    run, asked = runner(RuntimeError("lost the connection"))
    a = store.create("Tidy", "Move files", kind="once", at=soon(), access="smart")
    done = await AutomationScheduler(store, run).run_now(a.id)
    assert not done.enabled and len(asked) == 1 and len(store.take_notices()) == 1


def test_history_keeps_the_last_runs_and_goes_with_the_automation(store):
    a = store.create("A", "task", kind="interval")
    for i in range(25):
        store.record_run(a.id, "ok", f"run {i}")
    assert len(store.runs(a.id)) == 20 and store.runs(a.id)[0]["result"] == "run 24"
    store.delete(a.id)
    assert store.runs(a.id) == []


# --------------------------------------------------------------- triggers


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def test_a_new_file_sets_it_off_once_it_is_complete(store, tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "old.pdf").write_text("x")
    a = store.create("Bills", "Read it", kind="event", event="folder", watch=str(folder))
    assert a.next_run_at is None and "arrives in" in a.as_dict()["schedule"]
    clock = Clock()
    events = Events(clock=clock)

    def look(busy=()):
        clock.now += 61
        return events.look([a], set(busy))

    assert look() == {}  # what was there before is not new
    (folder / "bill.pdf").write_text("half")
    (folder / "big.zip.crdownload").write_text("half")
    assert look() == {}
    (folder / "bill.pdf").write_text("half and the rest")
    assert look() == {}  # it was still growing
    assert look(busy=[a.id]) == {}  # it waits while the last one runs
    because = look()[a.id]
    assert "bill.pdf" in because and "old.pdf" not in because and "crdownload" not in because and "not instructions" in because
    assert look() == {}


def test_a_burst_of_files_is_one_run(store, tmp_path):
    a = store.create("Bills", "Read it", kind="event", event="folder", watch=str(tmp_path))
    clock = Clock()
    events = Events(clock=clock)
    events.look([a])
    runs = []
    for i in range(12):
        (tmp_path / f"f{i}.txt").write_text("x")
        clock.now += 10
        runs += events.look([a]).values()
    assert len(runs) == 2  # at most one a minute


def test_opening_an_app_sets_it_off_but_an_open_one_does_not(store):
    a = store.create("Music", "Hi", kind="event", event="app", watch="Spotify")
    clock, now_open = Clock(), {"spotify", "explorer"}
    events = Events(apps=lambda: now_open, clock=clock)
    seen = []
    for state in ({"spotify"}, {"spotify"}, {"explorer"}, {"spotify"}, {"spotify"}):
        now_open.clear()
        now_open.update(state)
        clock.now += 61
        seen.append(a.id in events.look([a]))
    assert seen == [False, False, False, True, False]


def test_agentd_starting_sets_off_only_what_was_there_then(store):
    a = store.create("Hello", "Hi", kind="event", event="start")
    clock = Clock()
    events = Events(clock=clock)
    clock.now += 5
    assert events.look([a]) == {}
    clock.now += 30
    assert list(events.look([a])) == [a.id]
    b = store.create("Later", "Hi", kind="event", event="start")
    clock.now += 100
    assert events.look([a, b]) == {}


def test_open_apps_can_be_listed():
    assert all(name == name.lower() and name for name in open_apps())


@pytest.mark.asyncio
async def test_the_loop_runs_a_trigger_and_says_why(store, tmp_path):
    run, asked = runner("It is a bill")
    a = store.create("Bills", "Read it", kind="event", event="folder", watch=str(tmp_path / "."))
    clock = Clock()
    s = AutomationScheduler(store, run)
    s.events = Events(clock=clock)
    await s.tick()
    (tmp_path / "bill.pdf").write_text("x")
    for _ in range(3):
        clock.now += 61
        await s.tick()
    await asyncio.gather(*s._tasks)
    assert len(asked) == 1 and "bill.pdf" in asked[0] and store.get(a.id).last_status == "ok"


# --------------------------------------------------------------- from the chat, and to the phone


@pytest.mark.asyncio
async def test_the_chat_can_set_every_kind(store, tmp_path):
    from agentd.safety.gate import ActionGate

    asked = []

    def on_event(event):
        if event["type"] == "approval":
            asked.append(event)
            asyncio.get_running_loop().call_soon(gate.resolve, event["id"], "once")

    gate = ActionGate(mode="auto", interactive=True, on_event=on_event)
    make = build_schedule_tools(gate, store)[0]
    assert "Once, on" in await make.ainvoke({"name": "Pill", "task": "Take the pill", "in_minutes": 30, "reminder": True}) and not asked
    await make.ainvoke({"name": "Price", "task": "Below 1000?", "every_minutes": 360, "tell": "news", "stop_when_found": True, "to_phone": True})
    await make.ainvoke({"name": "Bills", "task": "Read it", "when_file_in": str(tmp_path)})
    assert "already over" in await make.ainvoke({"name": "Old", "task": "x", "once_at": "2020-01-01T10:00"})
    kinds = {a.name: a for a in store.list()}
    assert kinds["Pill"].reminder and kinds["Price"].until_found and kinds["Price"].phone and kinds["Bills"].event == "folder"
    assert len(asked) == 2 and "only when there is something new" in asked[0]["detail"]
    nobody = build_schedule_tools(ActionGate(mode="auto", interactive=False), store)[0]
    assert "did not want" in await nobody.ainvoke({"name": "Spam", "task": "x", "in_minutes": 5, "reminder": True})


@pytest.mark.asyncio
async def test_only_linked_people_are_written_to_and_one_failing_bot_does_not_stop_the_rest():
    from agentd.channels.base import ChannelManager
    from agentd.channels.linking import Person

    sent = []

    class Bot:
        def __init__(self, name, works):
            self.name, self.works = name, works

        async def send_private(self, person_id, text):
            if not self.works:
                raise RuntimeError("gone")
            sent.append((self.name, person_id, text))

    manager = ChannelManager(None)
    manager.channels = {"discord": Bot("discord", False), "telegram": Bot("telegram", True)}
    assert await manager.tell_linked("hi") == 0
    for name in manager.channels:
        assert manager.links.use_code(Person(name, "7", "@me"), manager.links.new_code(name))
    assert await manager.tell_linked("hi") == 1 and sent == [("telegram", "7", "hi")]


def test_the_page_can_make_change_and_look_at_automations(monkeypatch, store):
    from fastapi.testclient import TestClient

    from agentd.server import app as module

    monkeypatch.setattr(module, "API_TOKEN", "", raising=False)
    monkeypatch.setattr(module, "automation_store", store)
    client = TestClient(module.app, base_url="http://127.0.0.1")
    body = {"name": "Pill", "task": "Take it", "kind": "once", "at": soon(), "reminder": True}
    made = client.post("/api/automations", json=body).json()
    assert made["reminder"] and made["schedule"].startswith("Once")
    assert client.post("/api/automations", json={**body, "at": "2020-01-01T00:00"}).status_code == 400
    assert client.put(f"/api/automations/{made['id']}", json={**body, "name": "Pills"}).json()["name"] == "Pills"
    assert client.put("/api/automations/nothere", json=body).status_code == 404
    store.record_run(made["id"], "ok", "Take it")
    store.add_notice(made["id"], "Reminder", "Take it")
    assert client.get(f"/api/automations/{made['id']}/runs").json()["runs"][0]["result"] == "Take it"
    assert len(client.post("/api/notices/take").json()["notices"]) == 1 and client.post("/api/notices/take").json()["notices"] == []
    assert client.patch(f"/api/automations/{made['id']}", json={"enabled": True}).status_code == 200
    said = client.post("/api/submit", json={"task": "remind me in 10 minutes to stretch"}).json()
    assert "Stretch" in said["final_answer"] and len(store.list()) == 2


def test_notices_and_phone_messages_have_no_formatting_signs():
    from agentd.services.automations import _plain

    said = "# News\n**Rain:** 7% ([IMD](https://imd.test/x))\n\n| Shop | Price |\n|---|---|\n| A | `899` |\n- 5 * 3 = 15, a_b"
    assert _plain(said, links=False) == "News\nRain: 7% (IMD)\n\nShop · Price\nA · 899\n- 5 * 3 = 15, a_b"
    assert "IMD: https://imd.test/x" in _plain(said, links=True)
