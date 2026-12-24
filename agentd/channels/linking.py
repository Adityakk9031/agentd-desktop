"""Who may use the chat bots: only people linked with a one-time code from the app.

Anyone can find a Telegram bot or share a Discord server with one, and the
agent behind it controls this computer. So a bot obeys nobody until its owner
opens the app, asks for a code and sends that code to the bot. From then on the
bot obeys that account, and nobody else can give it tasks or press Approve.

People are remembered by the account id the chat service reports (names can be
changed or copied), in data/linked_accounts.json. Codes are only ever in memory.
"""

import hmac
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("agentd.channels.linking")

CODE_MINUTES = 10
# No 0/O, 1/I/L. Eight of these are about 850 billion codes: not guessable in ten minutes.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 8


class NotLinked(PermissionError):
    """Someone who is not linked tried to answer for the owner."""


@dataclass(frozen=True)
class Person:
    """Who sent a message or pressed a button, as the chat service itself reports it."""

    channel: str          # "telegram", "discord", "slack"
    id: str               # the service's own account id
    name: str = ""        # for showing only, never for deciding
    direct: bool = False  # they wrote to the bot privately, not in a group


def store_path() -> Path:
    return Path(os.getenv("AGENTD_LINKS_FILE") or Path("data") / "linked_accounts.json")


class LinkedPeople:
    def __init__(self) -> None:
        self._codes: Dict[str, Tuple[str, float]] = {}  # channel -> (code, when it stops working)

    # ------------------------------------------------------------- people

    def _load(self) -> Dict[str, List[Dict[str, str]]]:
        """Everyone linked. A missing or damaged file means nobody."""
        try:
            data = json.loads(store_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {channel: [p for p in people if isinstance(p, dict) and p.get("id")]
                for channel, people in data.items() if isinstance(people, list)}

    def _save(self, everyone: Dict[str, List[Dict[str, str]]]) -> None:
        path = store_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(everyone, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)

    def people(self, channel: str) -> List[Dict[str, str]]:
        return self._load().get(channel, [])

    def is_linked(self, person: Person) -> bool:
        return bool(person.id) and any(p["id"] == person.id for p in self.people(person.channel))

    def unlink(self, channel: str, person_id: str) -> bool:
        everyone = self._load()
        kept = [p for p in everyone.get(channel, []) if p["id"] != person_id]
        if len(kept) == len(everyone.get(channel, [])):
            return False
        self._save({**everyone, channel: kept})
        return True

    # -------------------------------------------------------------- codes

    def new_code(self, channel: str) -> str:
        """A code for one account on one chat app. Asking again replaces the last one."""
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        self._codes[channel] = (code, time.monotonic() + CODE_MINUTES * 60)
        return f"{code[:4]}-{code[4:]}"

    def use_code(self, person: Person, text: str) -> bool:
        """Link this person if the message is the code now shown in the app. A code works once."""
        code, until = self._codes.get(person.channel, ("", 0.0))
        if not code or not person.id:
            return False
        if time.monotonic() > until:
            del self._codes[person.channel]
            return False
        # "abcd efgh", "ABCD-EFGH" and "/start ABCDEFGH" are all fine
        said = re.sub(r"[\s-]", "", re.sub(r"^\s*/start\b", "", text or "")).upper()
        if not hmac.compare_digest(said.encode("utf-8"), code.encode("utf-8")):
            return False
        del self._codes[person.channel]
        everyone = self._load()
        others = [p for p in everyone.get(person.channel, []) if p["id"] != person.id]
        entry = {"id": person.id, "name": person.name[:80], "linked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self._save({**everyone, person.channel: others + [entry]})
        logger.info(f"Linked a {person.channel} account")
        return True
