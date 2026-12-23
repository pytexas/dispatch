# ABOUTME: Data models for the pretix-discord middleware.
# Contains all dataclasses used across activities and the workflow.

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any  # noqa: F401 - needed for raw JSON dict types


@dataclass(frozen=True)
class PretixOrder:
    """Parsed pretix order with display-ready fields.

    The buyer's email is left out on purpose: this is an activity result, so
    every field here is stored in Temporal workflow history.

    Attributes:
        code: Pretix order code.
        total: Order total formatted for display, e.g. ``$99.00``.
        event_name: Display name of the event.
        line_items: Product lines such as ``2x Individual - In Person``.
        attendees: Distinct attendee names in order, empty when pretix has
            none. Defaults to empty so results recorded before this field
            existed still decode on replay.
        vouchers: Distinct voucher codes redeemed on the order's tickets, or
            ``#<id>`` when a code couldn't be looked up. Empty when no voucher
            was used, and the default for results recorded before it existed.
    """

    code: str
    total: str
    event_name: str
    line_items: list[str]
    attendees: list[str] = field(default_factory=list)
    vouchers: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FetchOrderInput:
    """Input for the fetch_pretix_order activity."""

    organizer: str
    event: str
    code: str


@dataclass(frozen=True)
class DiscordField:
    """A single field in a Discord embed."""

    name: str
    value: str
    inline: bool = False


@dataclass(frozen=True)
class DiscordFooter:
    """Footer section of a Discord embed."""

    text: str


@dataclass(frozen=True)
class DiscordEmbed:
    """A Discord embed object.

    Attributes:
        title: Embed title.
        color: Embed sidebar color as an integer RGB value.
        fields: Embed fields in display order.
        footer: Embed footer.
        description: Text under the title. Empty sends none, and is the default for
            payloads recorded before it existed.
    """

    title: str
    color: int
    fields: list[DiscordField]
    footer: DiscordFooter
    description: str = ""


@dataclass(frozen=True)
class DiscordPayload:
    """Complete Discord webhook payload."""

    username: str
    embeds: list[DiscordEmbed]

    def to_dict(self) -> dict[str, Any]:  # Any: raw JSON output
        """Convert to a dict matching Discord's webhook JSON format.

        Returns:
            Dictionary matching Discord's webhook embed JSON structure.
        """
        return {
            "username": self.username,
            "embeds": [
                {
                    "title": embed.title,
                    # Only embeds with a description send the key
                    **({"description": embed.description} if embed.description else {}),
                    "color": embed.color,
                    "fields": [
                        {"name": f.name, "value": f.value, "inline": f.inline}
                        for f in embed.fields
                    ],
                    "footer": {"text": embed.footer.text},
                }
                for embed in self.embeds
            ],
        }


@dataclass(frozen=True)
class SendWebhookInput:
    """Input for the send_discord_webhook activity."""

    payload: DiscordPayload
    order_code: str


@dataclass(frozen=True)
class WebhookInput:
    """Input for the PretixWebhookWorkflow."""

    organizer: str
    event: str
    code: str
