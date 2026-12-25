"""Setting up a chat bot from the app: check its token with the service, start it, keep the token safe.

The person makes a bot with Telegram or Discord and pastes its token in Tools. The token is
checked first, so a wrong one is never kept, and is then stored like the model keys: in the
operating system's keychain, not in a file. No token is ever put in a message or the log.
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Tuple

import httpx

logger = logging.getLogger("agentd.channels.bots")

TOKEN_NAMES = {"telegram": "TELEGRAM_BOT_TOKEN", "discord": "DISCORD_BOT_TOKEN"}  # Slack needs two, and an app of its own

# Checked before the token is put into a web address or a header
_TELEGRAM = re.compile(r"\d{5,20}:[A-Za-z0-9_-]{30,80}")
_DISCORD = re.compile(r"[A-Za-z0-9_-]{18,40}\.[A-Za-z0-9_-]{5,12}\.[A-Za-z0-9_-]{25,80}")
_READS_MESSAGES = (1 << 18) | (1 << 19)  # Discord: "Message Content Intent" is on (large and small bots)
_DISCORD_NEEDS = 1024 | 2048 | 65536     # see channels, send messages, read message history


class BotError(ValueError):
    """Why a bot could not be connected, in words for the person."""


@dataclass(frozen=True)
class About:
    """What the service says about a bot: its name, and a page that opens it (or invites it)."""

    name: str
    url: str


async def _get(client: httpx.AsyncClient, url: str, service: str, headers: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
    try:
        response = await client.get(url, headers=headers)
        data = response.json()
    except (httpx.HTTPError, ValueError):  # the error's own text could hold the address, and so the token
        raise BotError(f"{service} could not be reached. Check your internet connection and try again.") from None
    if response.status_code == 429 or response.status_code >= 500:
        raise BotError(f"{service} is busy right now. Try again in a minute.")
    return response.status_code, data if isinstance(data, dict) else {}


async def _telegram(client: httpx.AsyncClient, token: str) -> About:
    if not _TELEGRAM.fullmatch(token):
        raise BotError("That does not look like a Telegram bot token. It has numbers, a colon and a long code, and comes from @BotFather.")
    base = f"https://api.telegram.org/bot{token}/"
    status, data = await _get(client, base + "getMe", "Telegram", {})
    if status != 200 or not data.get("ok"):
        raise BotError("Telegram does not accept this token. Copy it again from @BotFather.")
    username = str((data.get("result") or {}).get("username") or "")
    status, hook = await _get(client, base + "getWebhookInfo", "Telegram", {})
    if status == 200 and (hook.get("result") or {}).get("url"):
        raise BotError("Another program already uses this bot. Make a new bot for agentd with @BotFather.")
    return About(f"@{username}", f"https://t.me/{username}")


async def _discord(client: httpx.AsyncClient, token: str) -> About:
    if not _DISCORD.fullmatch(token):
        raise BotError("That does not look like a Discord bot token. It is on the Bot page of your application, under Reset Token.")
    headers = {"Authorization": f"Bot {token}"}
    status, app = await _get(client, "https://discord.com/api/v10/applications/@me", "Discord", headers)
    if status != 200:
        raise BotError("Discord does not accept this token. Reset it on your application's Bot page and copy the new one.")
    if not int(app.get("flags") or 0) & _READS_MESSAGES:
        raise BotError("The bot may not read messages yet. On its Bot page, turn on Message Content Intent, save, and try again.")
    name = str((app.get("bot") or {}).get("username") or app.get("name") or "your bot")
    return About(name, f"https://discord.com/oauth2/authorize?client_id={int(app['id'])}&scope=bot&permissions={_DISCORD_NEEDS}")


_CHECKS: Dict[str, Callable[[httpx.AsyncClient, str], Awaitable[About]]] = {"telegram": _telegram, "discord": _discord}


async def check(name: str, token: str) -> About:
    """Ask the service whose token this is. Raises BotError when it cannot be used."""
    async with httpx.AsyncClient(timeout=15) as client:
        return await _CHECKS[name](client, token)


_changing = asyncio.Lock()


async def connect(manager, name: str, token: str) -> About:
    """Check a token, start its bot in place of the one before, and keep the token for the next start."""
    from agentd.channels import make_channel
    from agentd.safety.keys import store_key

    if name not in TOKEN_NAMES:
        raise BotError("That bot cannot be set up here.")
    token = re.sub(r"^bot\s+", "", (token or "").strip(), flags=re.I)
    async with _changing:
        about = await check(name, token)
        channel = make_channel(name, token)
        channel.about = about
        await manager.replace(name, channel)
        await asyncio.to_thread(store_key, TOKEN_NAMES[name], token)
    logger.info(f"Connected a {name} bot")
    return about


async def disconnect(manager, name: str) -> None:
    """Stop a bot, forget its token and everybody linked to it."""
    from agentd.safety.keys import remove_key

    if name not in TOKEN_NAMES:
        raise BotError("That bot cannot be changed here.")
    async with _changing:
        for person in manager.links.people(name):
            manager.unlink(name, person["id"])  # also stops what they started
        await manager.replace(name, None)
        await asyncio.to_thread(remove_key, TOKEN_NAMES[name])
    logger.info(f"Disconnected the {name} bot")


async def look_up(manager) -> None:
    """After a start with saved tokens: learn each bot's name, or why it does not work."""
    for name, channel in list(manager.channels.items()):
        if name not in TOKEN_NAMES or channel.about is not None:
            continue
        try:
            channel.about = await check(name, channel.token)
        except BotError as exc:
            channel.problem = str(exc)
        except Exception as exc:
            logger.warning(f"Could not look up the {name} bot: {type(exc).__name__}")
