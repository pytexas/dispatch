# ABOUTME: Activities and message formatting for the meetup dispatch workflow.
# Posts to the marketing and organizers webhooks and creates the Discord scheduled event.

from __future__ import annotations

import httpx
from temporalio import activity
from temporalio.exceptions import ApplicationError

from meetup_dispatch.config import DISCORD_API_BASE, load_meetup_config
from meetup_dispatch.models import CreateEventInput, MeetupDispatchInput, PostWebhookInput

# External event (entity_type 3) with location text, never a stage-linked event:
# stage-linked events have a bug where the stage audio quality is bad.
EVENT_ENTITY_TYPE_EXTERNAL = 3
EVENT_PRIVACY_GUILD_ONLY = 2
EVENT_LOCATION = "PyTexas Stage"


def format_marketing_message(inp: MeetupDispatchInput, discord_event_link: str) -> str:
    """Format the marketing channel asset handoff message.

    Args:
        inp: The dispatch input with the month's details and asset links.
        discord_event_link: Link to the Discord event, or "TBD" if not created.

    Returns:
        The message content for the marketing webhook.
    """
    lines = [
        f"{inp.month} meetup assets are ready!",
        f"* Date: {inp.date_display}",
        f"* Talk: {inp.talk_title} - {inp.speaker_name}",
        f"* Promo blurb: {inp.promo_blurb}",
        f"* Card (Canva): {inp.canva_link}",
        f"* Card image (PNG): {inp.card_png_link}",
    ]
    if inp.speaker_socials:
        lines.append(f"* Speaker socials for tagging: {inp.speaker_socials}")
    lines.extend(
        [
            f"* Run of Show: {inp.run_of_show_link}",
            f"* Attendance form: {inp.attendance_form_link}",
            f"* Questions form: {inp.questions_form_link}",
            f"* Meetup.com event: {inp.meetup_com_link}",
            f"* Discord event: {discord_event_link}",
            f"* RSVP: {inp.rsvp_link}",
        ]
    )
    return "\n".join(lines)


def format_organizers_message(inp: MeetupDispatchInput, discord_event_link: str) -> str:
    """Format the organizers channel setup summary message.

    Args:
        inp: The dispatch input with the month's details and asset links.
        discord_event_link: Link to the Discord event, or "TBD" if not created.

    Returns:
        The message content for the organizers webhook.
    """
    lines = [
        f"{inp.month} meetup setup is done.",
        f"* {inp.date_display}: {inp.talk_title} - {inp.speaker_name}",
        f"* Run of Show: {inp.run_of_show_link}",
        f"* Card (Canva): {inp.canva_link}",
        f"* Discord event: {discord_event_link}",
        f"* Website PR: {inp.website_pr_link}",
    ]
    if inp.still_manual:
        lines.append(f"* Still manual: {inp.still_manual}")
    return "\n".join(lines)


async def _post_webhook(url: str, inp: PostWebhookInput) -> None:
    activity.logger.info("Posting to the %s webhook", inp.channel)
    async with httpx.AsyncClient() as client:
        response = await client.post(url, json={"content": inp.content})
        response.raise_for_status()
    activity.logger.info("Posted to the %s webhook (HTTP %s)", inp.channel, response.status_code)


@activity.defn
async def post_marketing_webhook(inp: PostWebhookInput) -> None:
    """POST the asset handoff message to the marketing channel webhook.

    Args:
        inp: The message content and channel label.

    Raises:
        httpx.HTTPStatusError: If Discord returns a non-2xx response.
    """
    config = load_meetup_config()
    await _post_webhook(config.marketing_webhook_url, inp)


@activity.defn
async def post_organizers_webhook(inp: PostWebhookInput) -> None:
    """POST the setup summary message to the meetup organizers channel webhook.

    Args:
        inp: The message content and channel label.

    Raises:
        httpx.HTTPStatusError: If Discord returns a non-2xx response.
    """
    config = load_meetup_config()
    await _post_webhook(config.meetup_webhook_url, inp)


@activity.defn
async def create_discord_event(inp: CreateEventInput) -> str:
    """Create the external Discord scheduled event for the meetup.

    Args:
        inp: Event name, description, and start/end times in ISO 8601 UTC.

    Returns:
        The event link, e.g. https://discord.com/events/<guild_id>/<event_id>.

    Raises:
        ApplicationError: Non-retryable, if the bot token is not configured.
        httpx.HTTPStatusError: If Discord returns a non-2xx response.
    """
    config = load_meetup_config()
    if config.discord_bot_token is None:
        raise ApplicationError("PYTEXAS_DISCORD_BOT_TOKEN is not configured", non_retryable=True)

    activity.logger.info("Creating Discord event %s", inp.name)
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{DISCORD_API_BASE}/guilds/{config.guild_id}/scheduled-events",
            headers={"Authorization": f"Bot {config.discord_bot_token}"},
            json={
                "name": inp.name,
                "description": inp.description,
                "scheduled_start_time": inp.start_time_utc,
                "scheduled_end_time": inp.end_time_utc,
                "privacy_level": EVENT_PRIVACY_GUILD_ONLY,
                "entity_type": EVENT_ENTITY_TYPE_EXTERNAL,
                "entity_metadata": {"location": EVENT_LOCATION},
            },
        )
        response.raise_for_status()

    event_id = response.json()["id"]
    activity.logger.info("Created Discord event %s", event_id)
    return f"https://discord.com/events/{config.guild_id}/{event_id}"
