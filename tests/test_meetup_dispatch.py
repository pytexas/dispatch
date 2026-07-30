# ABOUTME: Tests for the MonthlyMeetupDispatch Temporal workflow.
# Validates event creation, both webhook posts, and the token-missing skip path.

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from meetup_dispatch.activities import format_marketing_message, format_organizers_message
from meetup_dispatch.models import (
    CreateEventInput,
    DispatchResult,
    MeetupDispatchInput,
    PostWebhookInput,
)
from meetup_dispatch.workflow import MonthlyMeetupDispatch

SAMPLE_INPUT = MeetupDispatchInput(
    month="August 2026",
    date_display="Tuesday, August 4 at 8:00 PM Central",
    start_time_utc="2026-08-05T01:00:00Z",
    end_time_utc="2026-08-05T02:00:00Z",
    talk_title="Automating the Monthly Meetup",
    speaker_name="Mason Egger",
    promo_blurb="A talk about automating everything.",
    canva_link="https://www.canva.com/d/deck",
    card_png_link="https://drive.google.com/file/d/card",
    run_of_show_link="https://docs.google.com/document/d/ros",
    attendance_form_link="https://forms.gle/attendance",
    questions_form_link="https://forms.gle/questions",
    still_manual="Canva page title rename, meetup.com event",
)

EVENT_LINK = "https://discord.com/events/1012382914035597372/999"


# Mock activities that record calls for verification
marketing_calls: list[PostWebhookInput] = []
organizers_calls: list[PostWebhookInput] = []
event_calls: list[CreateEventInput] = []


@activity.defn(name="post_marketing_webhook")
async def mock_post_marketing_webhook(inp: PostWebhookInput) -> None:
    marketing_calls.append(inp)


@activity.defn(name="post_organizers_webhook")
async def mock_post_organizers_webhook(inp: PostWebhookInput) -> None:
    organizers_calls.append(inp)


@activity.defn(name="create_discord_event")
async def mock_create_discord_event(inp: CreateEventInput) -> str:
    event_calls.append(inp)
    return EVENT_LINK


@activity.defn(name="create_discord_event")
async def mock_create_discord_event_unconfigured(inp: CreateEventInput) -> str:
    event_calls.append(inp)
    raise ApplicationError("PYTEXAS_DISCORD_BOT_TOKEN is not configured", non_retryable=True)


@pytest.fixture(autouse=True)
def _clear_call_logs() -> None:
    marketing_calls.clear()
    organizers_calls.clear()
    event_calls.clear()


MOCK_ACTIVITIES: list[Callable[..., Any]] = [
    mock_post_marketing_webhook,
    mock_post_organizers_webhook,
    mock_create_discord_event,
]


async def run_dispatch(activities: list[Callable[..., Any]]) -> DispatchResult:
    task_queue = str(uuid.uuid4())
    async with await WorkflowEnvironment.start_local() as env:
        async with Worker(
            env.client,
            task_queue=task_queue,
            workflows=[MonthlyMeetupDispatch],
            activities=activities,
        ):
            return await env.client.execute_workflow(
                MonthlyMeetupDispatch.run,
                SAMPLE_INPUT,
                id=str(uuid.uuid4()),
                task_queue=task_queue,
            )


class TestMonthlyMeetupDispatch:
    async def test_creates_event_then_posts_both_webhooks(self) -> None:
        result = await run_dispatch(MOCK_ACTIVITIES)

        assert len(event_calls) == 1
        assert event_calls[0].name == "PyTexas Virtual Meetup - August 2026"
        assert len(marketing_calls) == 1
        assert len(organizers_calls) == 1
        assert result.discord_event_link == EVENT_LINK
        assert result.notes == []

    async def test_marketing_message_contains_assets_and_event_link(self) -> None:
        await run_dispatch(MOCK_ACTIVITIES)

        content = marketing_calls[0].content
        assert "Automating the Monthly Meetup - Mason Egger" in content
        assert SAMPLE_INPUT.canva_link in content
        assert SAMPLE_INPUT.card_png_link in content
        assert EVENT_LINK in content
        assert SAMPLE_INPUT.rsvp_link in content

    async def test_organizers_message_contains_summary(self) -> None:
        await run_dispatch(MOCK_ACTIVITIES)

        content = organizers_calls[0].content
        assert "August 2026 meetup setup is done." in content
        assert SAMPLE_INPUT.run_of_show_link in content
        assert SAMPLE_INPUT.still_manual in content

    async def test_missing_bot_token_skips_event_but_still_posts(self) -> None:
        result = await run_dispatch(
            [
                mock_post_marketing_webhook,
                mock_post_organizers_webhook,
                mock_create_discord_event_unconfigured,
            ]
        )

        assert result.discord_event_link == "TBD"
        assert len(result.notes) == 1
        assert len(marketing_calls) == 1
        assert len(organizers_calls) == 1
        assert "TBD" in marketing_calls[0].content


class TestMessageFormatting:
    def test_socials_line_omitted_when_empty(self) -> None:
        message = format_marketing_message(SAMPLE_INPUT, discord_event_link=EVENT_LINK)
        assert "Speaker socials" not in message

    def test_socials_line_present_when_set(self) -> None:
        inp = MeetupDispatchInput(
            **{**SAMPLE_INPUT.__dict__, "speaker_socials": "@mason@fosstodon.org"}
        )
        message = format_marketing_message(inp, discord_event_link=EVENT_LINK)
        assert "Speaker socials for tagging: @mason@fosstodon.org" in message

    def test_organizers_message_includes_website_pr(self) -> None:
        message = format_organizers_message(SAMPLE_INPUT, discord_event_link=EVENT_LINK)
        assert "Website PR: TBD" in message
