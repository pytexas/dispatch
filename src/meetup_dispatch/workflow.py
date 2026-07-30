# ABOUTME: Temporal workflow that dispatches monthly meetup announcements.
# Creates the Discord event, then posts the marketing and organizers webhooks.

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from meetup_dispatch.activities import (
        create_discord_event,
        format_marketing_message,
        format_organizers_message,
        post_marketing_webhook,
        post_organizers_webhook,
    )
    from meetup_dispatch.models import (
        CreateEventInput,
        DispatchResult,
        MeetupDispatchInput,
        PostWebhookInput,
    )

RETRY_POLICY = RetryPolicy(maximum_attempts=5)


@workflow.defn
class MonthlyMeetupDispatch:
    """Workflow that announces a booked meetup across all channels.

    The Discord event is created first so both messages can link it; if event
    creation is unconfigured or exhausts its retries, the messages still go
    out with a TBD link and the result carries a note.
    """

    @workflow.run
    async def run(self, inp: MeetupDispatchInput) -> DispatchResult:
        workflow.logger.info("Dispatching %s meetup announcements", inp.month)
        notes: list[str] = []

        try:
            discord_event_link = await workflow.execute_activity(
                create_discord_event,
                CreateEventInput(
                    name=f"PyTexas Virtual Meetup - {inp.month}",
                    description=f"{inp.talk_title} - {inp.speaker_name}\n\n{inp.promo_blurb}",
                    start_time_utc=inp.start_time_utc,
                    end_time_utc=inp.end_time_utc,
                ),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RETRY_POLICY,
            )
        except ActivityError as err:
            cause = err.cause
            detail = cause.message if isinstance(cause, ApplicationError) else str(err)
            workflow.logger.warning("Discord event creation skipped: %s", detail)
            discord_event_link = "TBD"
            notes.append(f"Discord event not created: {detail}")

        await workflow.execute_activity(
            post_marketing_webhook,
            PostWebhookInput(
                content=format_marketing_message(inp, discord_event_link),
                channel="marketing",
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RETRY_POLICY,
        )

        await workflow.execute_activity(
            post_organizers_webhook,
            PostWebhookInput(
                content=format_organizers_message(inp, discord_event_link),
                channel="organizers",
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RETRY_POLICY,
        )

        workflow.logger.info("%s meetup announcements dispatched", inp.month)
        return DispatchResult(discord_event_link=discord_event_link, notes=notes)
