"""Channel integrations (Telegram / Discord / Slack) + the shared manager.

`build_channel_manager` reads env vars and registers only the channels that
are actually configured, so the app runs unchanged with zero channels.
Adapters are imported lazily so optional SDKs stay optional.
"""

import importlib
import logging
import os

from agentd.channels.base import (  # noqa: F401
    ChannelManager,
    MessagingChannel,
    format_approval_card,
    format_task_reply,
)

logger = logging.getLogger("channels")

# env var that must be set -> adapter module path
_CHANNELS = (
    ("TELEGRAM_BOT_TOKEN", "agentd.channels.telegram", "TelegramChannel"),
    ("DISCORD_BOT_TOKEN", "agentd.channels.discord", "DiscordChannel"),
    ("SLACK_APP_TOKEN", "agentd.channels.slack", "SlackChannel"),
)


def make_channel(name: str, token: str) -> MessagingChannel:
    """The bot of one service, with a token given in the app."""
    for _, module_name, class_name in _CHANNELS:
        if module_name.endswith(f".{name}"):
            return getattr(importlib.import_module(module_name), class_name)(token)
    raise ValueError(f"No chat app is called {name}")


def build_channel_manager(workflow_service) -> ChannelManager:
    """Register every configured channel; skip the rest silently."""
    manager = ChannelManager(workflow_service)
    for env_var, module_name, class_name in _CHANNELS:
        if not os.getenv(env_var):
            continue
        try:
            adapter_cls = getattr(importlib.import_module(module_name), class_name)
            manager.register(adapter_cls())
        except Exception as exc:
            logger.warning(f"Failed to initialize {class_name} ({env_var} set): {type(exc).__name__}")
    return manager
