"""Discord channel — gateway bot, outbound connection (no public URL needed).

Env vars:
- DISCORD_BOT_TOKEN: from the Discord Developer Portal (enable the
  MESSAGE CONTENT privileged intent for the application).
- DISCORD_ALLOWED_CHANNEL_IDS: optional comma-separated channel ids. When
  empty, the bot answers in any channel it can see (plus DMs).

Either way only people linked in the app are obeyed (see linking.py).

Inbound messages become tasks; the agent's questions arrive with buttons.
Below-threshold results arrive as Approve/Reject message components.
"""

import asyncio
import logging
import os
from typing import Any, Optional, Set

import discord

from agentd.channels.base import MessagingChannel, format_approval_card
from agentd.channels.linking import NotLinked, Person

logger = logging.getLogger("agentd.channels.discord")


class ApprovalView(discord.ui.View):
    """Approve/Reject buttons bound to one pending approval."""

    def __init__(self, manager, approval_id: str):
        super().__init__(timeout=None)
        self.manager = manager
        self.approval_id = approval_id

    async def _resolve(self, interaction: discord.Interaction, decision: str) -> None:
        person = Person("discord", str(interaction.user.id), str(interaction.user))
        try:
            note = await self.manager.handle_approval_callback(self.approval_id, decision, person)
        except NotLinked as exc:  # the buttons stay for the owner
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.edit_message(content=note, view=None)

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, emoji="✅")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._resolve(interaction, "approved")

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger, emoji="❌")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._resolve(interaction, "rejected")


class DiscordChannel(MessagingChannel):
    """discord.py gateway client running inside the FastAPI event loop."""

    name = "discord"

    def __init__(self, token: Optional[str] = None, allowed_channel_ids: Optional[str] = None):
        super().__init__()
        self.token = token or os.getenv("DISCORD_BOT_TOKEN")
        raw = (
            allowed_channel_ids
            if allowed_channel_ids is not None
            else os.getenv("DISCORD_ALLOWED_CHANNEL_IDS", "")
        )
        self.allowed: Set[int] = {int(x) for x in raw.replace(" ", "").split(",") if x}
        self._client: Optional[discord.Client] = None
        self._task: Optional[asyncio.Task] = None

    @property
    def configured(self) -> bool:
        return bool(self.token)

    # ------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        if not self.configured:
            return
        intents = discord.Intents.default()
        intents.message_content = True
        self._client = discord.Client(intents=intents)
        self._register_events()
        self._task = asyncio.create_task(self._run())
        logger.info("Discord gateway connecting (allowed channels: %s)", self.allowed or "any, linked people only")

    async def _run(self) -> None:
        assert self._client is not None
        try:
            await self._client.start(self.token)
        except asyncio.CancelledError:
            raise
        except discord.LoginFailure:
            self.problem = "Discord no longer accepts this bot's token. Paste a new one from its Bot page."
        except discord.PrivilegedIntentsRequired:
            self.problem = "The bot may not read messages. On its Bot page, turn on Message Content Intent, then connect it again."
        except Exception as exc:
            self.problem = "The connection to Discord was lost. Connect the bot again, or restart agentd."
            logger.warning(f"Discord stopped: {type(exc).__name__}")

    async def stop(self) -> None:
        if self._client:
            await self._client.close()
        if self._task:
            self._task.cancel()

    def _register_events(self) -> None:
        assert self._client is not None
        client = self._client

        @client.event
        async def on_ready():  # pragma: no cover - network lifecycle
            logger.info(f"Discord bot ready as {client.user}")

        @client.event
        async def on_message(message: discord.Message):  # pragma: no cover - network lifecycle
            await self._handle_message(message)

    async def _handle_message(self, message: discord.Message) -> None:
        if message.author.bot or message.webhook_id or not (message.content or "").strip():
            return
        direct = message.guild is None
        if self.allowed and not direct and message.channel.id not in self.allowed:
            return
        assert self.manager is not None
        person = Person("discord", str(message.author.id), str(message.author), direct)
        reply = await self.manager.handle_text(self, message.content, str(message.channel.id), person)
        if reply:
            await message.reply(reply[:2000])

    # ---------------------------------------------------------------- cards

    async def send_approval(self, approval) -> None:
        channel = self._get_channel(approval.chat_ref)
        if channel is None:
            logger.warning(f"Discord channel {approval.chat_ref} not found for approval")
            return
        view = ApprovalView(self.manager, approval.id)
        await channel.send(format_approval_card(approval)[:2000], view=view)

    async def send_text(self, chat_ref: str, text: str) -> None:
        channel = self._get_channel(chat_ref)
        if channel is not None:
            await channel.send(text[:2000])

    async def send_private(self, person_id: str, text: str) -> None:
        if self._client is not None:
            person = self._client.get_user(int(person_id)) or await self._client.fetch_user(int(person_id))
            await person.send(text[:2000])

    def _get_channel(self, chat_ref: str) -> Optional[Any]:
        if self._client is None:
            return None
        try:
            return self._client.get_channel(int(chat_ref))
        except (TypeError, ValueError):
            return None
