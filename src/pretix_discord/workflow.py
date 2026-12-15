# ABOUTME: Temporal workflow that orchestrates the pretix-to-Discord pipeline.
# Chains fetch_pretix_order -> format_discord_embed -> send_discord_webhook.

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from pretix_discord.discord_activities import (
        format_discord_embed,
        send_discord_webhook,
    )
    from pretix_discord.models import FetchOrderInput, SendWebhookInput, WebhookInput
    from pretix_discord.pretix_activities import fetch_pretix_order

# Retry each activity for about 24 hours, then fail the workflow so a dead order or a
# deleted Discord webhook shows up as a failure instead of retrying forever. The backoff
# is 1s doubling to a 100s cap (Temporal's defaults, spelled out because the attempt
# count depends on them): the first 7 retries take 127s, then 863 more at 100s reach
# 24h 0m 27s, so 870 retries, or 871 attempts. Attempts that hang to the 30s
# start-to-close timeout stretch it to ~31h. Bounded by attempts rather than wall time
# because an attempt only counts when a worker runs it: a stalled or missing worker
# burns none of the budget.
RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=100),
    maximum_attempts=871,
)


@workflow.defn
class PretixWebhookWorkflow:
    """Workflow that fetches a pretix order and sends a Discord notification."""

    @workflow.run
    async def run(self, inp: WebhookInput) -> None:
        workflow.logger.info("Processing order %s for event %s", inp.code, inp.event)

        order = await workflow.execute_activity(
            fetch_pretix_order,
            FetchOrderInput(
                organizer=inp.organizer,
                event=inp.event,
                code=inp.code,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RETRY_POLICY,
        )

        payload = format_discord_embed(order)

        await workflow.execute_activity(
            send_discord_webhook,
            SendWebhookInput(payload=payload, order_code=inp.code),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RETRY_POLICY,
        )

        workflow.logger.info("Order %s successfully posted to Discord", inp.code)
