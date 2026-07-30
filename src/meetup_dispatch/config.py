# ABOUTME: Configuration module for the meetup dispatch workflow.
# Loads and validates settings from environment variables.

from __future__ import annotations

import os
from dataclasses import dataclass

PYTEXAS_GUILD_ID = "1012382914035597372"
DISCORD_API_BASE = "https://discord.com/api/v10"


@dataclass(frozen=True)
class MeetupSettings:
    """Meetup dispatch settings loaded from environment variables."""

    marketing_webhook_url: str
    meetup_webhook_url: str
    discord_bot_token: str | None
    guild_id: str = PYTEXAS_GUILD_ID


def load_meetup_config() -> MeetupSettings:
    """Load meetup dispatch configuration from environment variables.

    The bot token is optional; without it the Discord event activity reports
    itself as unconfigured instead of failing the whole dispatch.

    Returns:
        Validated settings for the meetup dispatch activities.

    Raises:
        ValueError: If ``PYTEXAS_MARKETING_WEBHOOK`` or ``PYTEXAS_MEETUP_WEBHOOK``
            is missing.
    """
    marketing_webhook_url = os.environ.get("PYTEXAS_MARKETING_WEBHOOK")
    if not marketing_webhook_url:
        raise ValueError("PYTEXAS_MARKETING_WEBHOOK environment variable is required")

    meetup_webhook_url = os.environ.get("PYTEXAS_MEETUP_WEBHOOK")
    if not meetup_webhook_url:
        raise ValueError("PYTEXAS_MEETUP_WEBHOOK environment variable is required")

    return MeetupSettings(
        marketing_webhook_url=marketing_webhook_url,
        meetup_webhook_url=meetup_webhook_url,
        discord_bot_token=os.environ.get("PYTEXAS_DISCORD_BOT_TOKEN") or None,
        guild_id=os.environ.get("PYTEXAS_GUILD_ID", PYTEXAS_GUILD_ID),
    )
