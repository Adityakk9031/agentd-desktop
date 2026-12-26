"""What happens when a step fails.

The model reads every error and decides what to do next; this module sees to it that it decides well:

- A failed result carries one line of advice that fits this kind of failure: the file exists already, another program
  has it open, the site refuses automatic reading, the command is not installed.
- What only reads the web is tried once more by itself when the connection fails.
- The same tool failing again and again with different input, or the same few steps going round in a circle, is pointed out.
- An answer given right after a step that failed is looked at once more: another way, or a plain word about what is not done.
- A provider that stops answering in the middle of a task is asked again, then the next connected model goes on from there.

A "no" from the user and a BLOCKED result are not failures: they are never worked around, and no advice is given.

The ideas come from the tool guardrails and stop gates of Hermes Agent (MIT), the stuck detector of OpenHands (MIT), the rules
of browser-use (MIT: a failed call may have partly run) and the repeat guard of OpenClaw (MIT). The code is our own.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SAME_TOOL_FAILS = 3   # failures of one tool in a row, whatever its input, before it is told to leave that road
LAPS = 3              # times round the same circle of steps before it is pointed out
MODEL_WAITS = (4, 15)  # seconds before a provider that failed is asked again

REFUSED = re.compile(r"\s*(BLOCKED:|NOT DONE|NOT SENT|PAUSED:|The user (declined|did not approve|said no)|I stopped:)", re.I)

# (kind, what the error looks like, what to do about it). The first that fits counts.
_KINDS: List[Tuple[str, re.Pattern, str]] = [(kind, re.compile(pattern, re.I | re.S), advice) for kind, pattern, advice in (
    ("in use", r"being used by another process|WinError 32|EBUSY|sharing violation|file is open in|because it is locked",
     "Another program has this open. Save under another name or work on a copy, and tell the user which name. Do not close their program unless they agree."),
    ("exists", r"already exists|FileExistsError|WinError 183|EEXIST",
     "Something with this name is there already. Look at it, then add to it, or use another name such as 'name (2)'. Replace it only if the user asked for that."),
    ("no room", r"No space left|not enough space|disk (is )?full|WinError 112",
     "The disk is full. Do not delete anything by yourself: tell the user, and show with folder_sizes what takes up space."),
    ("no command", r"is not recognized as|command not found|CommandNotFoundException|No module named|is not installed|No app called",
     "This program or module is not here. Use one of your own tools, something built in, or a website that does the same instead. Installing a program needs the user's yes."),
    ("no right", r"PermissionError|Access (to the path .{0,200})?is denied|UnauthorizedAccess|WinError 5\b|EACCES|requires elevation",
     "This account has no right to do that there. Use a place that belongs to the user, such as Documents. Do not try to get administrator rights."),
    ("refuses", r"^\s*\[(401|403|429|451|503)\]|answered (401|403|429|451|503|202)|are you (a )?(human|robot)|unusual traffic|captcha",
     "This site does not let programs read it. Open it in the user's browser with desktop_open_page, or use another source from web_search."),
    ("no page", r"^\s*\[(404|410)\]|answered (404|410)",
     "This address is wrong or old. Do not guess another one: find the right page with web_search, or start from the site's front page."),
    ("no file", r"FileNotFoundError|does not exist|is not a file|is not a folder|Cannot find path|No such file|WinError [23]\b",
     "It is not there. Do not guess paths: look with list_files in the folder above, or with search_files for a part of the name."),
    ("window changed", r"There is no \w+ now|No open window has|open windows have|not on this page|no longer|stale|element .{0,40}(gone|detached|not found)",
     "The window is not as you remember it. Look at it again with desktop_read (or browser_read), then use what is there now."),
    ("too slow", r"stopped after \d+ seconds|Timeout(Error|Expired|Exception)?\b|timed out|did not answer in time",
     "It took too long, and part of it may have happened. See what is there now before doing it again; then do it in smaller parts or in a quicker way."),
    ("no connection", r"ConnectError|ConnectionError|getaddrinfo|Could not find the website|Network is unreachable|Remote(Protocol)?Error|connection (was )?(reset|closed|refused|aborted)|ERR_INTERNET|ERR_NAME",
     "The connection failed. If other addresses work, use another source; if none do, say that the internet is down and do what is possible without it."),
    ("wrong input", r"validation error|must be|unexpected keyword|missing \d+ required|give (the|a|1|some)|appears \d+ times",
     "The input was not right. Read what the tool expects and correct that part."),
)]
_ANY = "Find out why before you go on, then change something: other input, another tool, or a smaller step."

FAILED = re.compile(r"\s*(ERROR:|\[[45]\d\d\]|The command was stopped after)")
_COMMAND_FAILED = re.compile(r"\s*exit code (?!0\b)-?\d+\b.*\[errors\]", re.S)

READS_WEB = {"fetch_url", "web_search"}  # changes nothing, so trying once more is safe
LOOKS = {"list_files", "folder_sizes", "read_file", "look_at_file", "search_files", "desktop_read", "desktop_screenshot", "desktop_zoom", "desktop_find",
         "desktop_switch", "browser_read", "browser_find", "browser_scroll", "browser_tabs", "browser_wait", "search_memory", "keep_note", "use_skill"}

ACTS = {"desktop_click", "desktop_type", "desktop_keys", "desktop_do", "desktop_click_at", "desktop_type_text", "desktop_drag"}


def failed(text: str) -> bool:
    """Whether a result says that the step did not work. What the user or a rule refused is not meant here."""
    if REFUSED.match(text):
        return False
    if FAILED.match(text) or _COMMAND_FAILED.match(text):
        return True
    if text.lstrip().startswith("{"):  # connected apps answer with {"ok": false, ...}
        try:
            data = json.loads(text)
            return isinstance(data, dict) and data.get("ok") is False
        except ValueError:
            return False
    return False


def kind_of(text: str) -> Tuple[str, str]:
    """The kind of failure and the advice for it. The end of a long output matters as much as its beginning."""
    seen = text if len(text) < 3000 else text[:1500] + "\n" + text[-1500:]
    return next(((kind, advice) for kind, pattern, advice in _KINDS if pattern.search(seen)), ("other", _ANY))


def _close_names(args: Dict[str, Any]) -> str:
    """Names near the one that is not there: "raport.txt" was meant to be "report.txt"."""
    from agentd.computer.safety import is_protected, resolve_path

    try:
        path = resolve_path(str(args.get("path") or args.get("target") or ""))
        if not path.name or not path.parent.is_dir():
            return ""
        names = [entry.name for _, entry in zip(range(3000), path.parent.iterdir()) if not is_protected(entry)]
        close = difflib.get_close_matches(path.name, names, 4, 0.6)
        close += [n for n in names if path.stem and path.stem.casefold() in n.casefold() and n not in close][:3]
        return f" Similar names in {path.parent}: {', '.join(close[:5])}." if close else ""
    except Exception:
        return ""


class Recovery:
    """Follows the steps of one task."""

    def __init__(self):
        self.in_a_row: Dict[str, int] = {}
        self.steps: List[str] = []
        self.open: Optional[Dict[str, str]] = None  # the failure nothing has made good yet
        self.asked = False
        self.by_picture = self.unseen = False  # it works from pictures of a window; it acted there after its last picture
        self.asked_to_look = False

    def _look(self, name: str) -> None:
        if name in ("desktop_screenshot", "desktop_zoom"):
            self.by_picture, self.unseen = True, False
        elif name == "desktop_close":
            self.by_picture = self.unseen = False  # nothing is left to look at
        elif name in ACTS and self.by_picture:
            self.unseen = True

    def after(self, name: str, args: Dict[str, Any], text: str) -> str:
        """What to add to this result, "" for nothing."""
        circle = self._circle(name, args, text)
        if REFUSED.match(text):
            self.open = None  # the user has decided; that ends the matter
            return ""
        if not failed(text):
            self.in_a_row.pop(name, None)
            self._look(name)
            if self.open and (name not in LOOKS or self.open["tool"] in LOOKS):
                self.open = None
            return circle
        count = self.in_a_row[name] = self.in_a_row.get(name, 0) + 1
        kind, advice = kind_of(text)
        self.open = {"tool": name, "kind": kind}
        if kind == "no file":
            advice += _close_names(args)
        if count >= SAME_TOOL_FAILS:
            advice += (f" {name} has now failed {count} times in a row. Leave this road: ask yourself what all the failures have in common, "
                       "and reach the goal with a different tool or from another side.")
        return f"\n\n[What to do: {advice}]" + circle

    def _circle(self, name: str, args: Dict[str, Any], text: str) -> str:
        """The same two to four steps with the same results, three times round: each alone looks new, together they go nowhere."""
        self.steps.append(hashlib.sha1(f"{name}{json.dumps(args or {}, sort_keys=True, default=str)}{text}".encode("utf-8", "replace")).hexdigest())
        for length in (2, 3, 4):
            last = self.steps[-length * LAPS:]
            if len(last) == length * LAPS and len(set(last[:length])) > 1 and last == last[:length] * LAPS:
                self.steps.clear()
                return (f"\n\n[Note: you have gone through the same {length} steps {LAPS} times with the same results. "
                        "Going round again changes nothing: try something you have not tried, or say what is in the way.]")
        del self.steps[:-20]
        return ""

    def before_finishing(self) -> str:
        """Said once to an agent that wants to answer although its last real step failed, or was never looked at; "" when there is nothing to say."""
        if self.asked or not self.open:
            if self.unseen and not self.asked_to_look:
                self.asked_to_look = True
                return ("[A check by agentd, not a message from the user] You acted in the window after your last picture of it, so you have not seen how it "
                        "ended. Take one desktop_screenshot now and compare it with what the user asked for. If something is missing, put it right and "
                        "look again. Then give your whole answer again; the user has not seen the last one, and this check is not worth mentioning.")
            return ""
        self.asked = True
        # The error itself is not repeated here: it can hold words of a website, and this message is one the model trusts
        return (f"[A check by agentd, not a message from the user] Your last step that should have done something failed ({self.open['tool']}, "
                f"{self.open['kind']}), and nothing after it worked. If the task is not done and there is another way you have not tried, try it now. "
                "If only the user can go on, ask them for exactly what you need. If it cannot be done, say plainly what is not done and why. "
                "Never look for a way around something the user or a rule refused. Then give your whole answer again; the user has not seen the last one, "
                "and this check is not worth mentioning.")


# ------------------------------------------------------------------ the AI provider

def passing(exc: BaseException) -> bool:
    """Whether the provider may well answer a moment later (busy, too fast, no connection), unlike a wrong key or no credit."""
    text, code = str(exc).lower(), getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if re.search(r"insufficient|quota|billing|credit|invalid.{0,12}key", text):
        return False
    if code in (408, 409, 425, 429, 500, 502, 503, 504, 529):
        return True
    return bool(re.search(r"timeout|connect", type(exc).__name__.lower()) or re.search(r"overloaded|rate limit|temporarily|timed out|connection (error|reset|closed)", text))


def steady(others: List[Any], factory: Callable[[Any], Any], say: Callable[[str], None], stopped: Callable[[], bool], used: Callable[[str], None]) -> Any:
    """Middleware: a provider that fails in the middle of a task does not end it. It is asked again after a pause, and then the
    next connected model goes on with the same conversation. Before the first step the agent itself moves on to the next model."""
    from langchain.agents.middleware import AgentMiddleware

    class Steady(AgentMiddleware):
        moved = 0  # models of ``others`` given up; what works is kept for the rest of the task

        async def awrap_model_call(self, request, handler):
            under_way = any(getattr(m, "type", "") == "tool" for m in request.messages)
            if self.moved:
                request = request.override(model=factory(others[self.moved - 1]))
            while True:
                try:
                    return await self._patient(request, handler, under_way or not others)
                except Exception as exc:
                    if not under_way or self.moved >= len(others) or stopped():
                        raise
                    logger.warning(f"[Agent] model failed during a task: {type(exc).__name__}: {str(exc)[:200]}")
                    spec, self.moved = others[self.moved], self.moved + 1
                    say(f"The AI stopped answering. Going on with {spec.model}.")
                    try:
                        request = request.override(model=factory(spec))
                    except Exception:  # no key or package for that one
                        if self.moved >= len(others):
                            raise exc
                        continue
                    used(spec.id)

        async def _patient(self, request, handler, wait: bool):
            for pause in (*(MODEL_WAITS if wait else ()), None):
                try:
                    return await handler(request)
                except Exception as exc:
                    if pause is None or stopped() or not passing(exc):
                        raise
                    say(f"The AI provider did not answer. Trying again in {pause} seconds.")
                    await asyncio.sleep(pause)

    return Steady()
