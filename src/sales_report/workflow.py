# ABOUTME: Temporal workflow that posts the weekly ticket sales report to Discord.
# Chains fetch_sales_figures -> format_sales_report_embed -> send_discord_webhook.

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from pretix_discord.discord_activities import send_discord_webhook
    from pretix_discord.models import SendWebhookInput
    from pretix_discord.workflow import RETRY_POLICY
    from sales_report.activities import (
        fetch_sales_figures,
        format_sales_report_embed,
        report_week,
    )
    from sales_report.models import FetchSalesInput, SalesReportInput


@workflow.defn
class WeeklySalesReportWorkflow:
    """Workflow that posts last week's pretix ticket sales to the order channel.

    Started by the weekly-sales-report schedule every Monday morning. It reuses
    the pretix workflow's retry policy (about 24 hours per activity), which is well
    inside the week before the next report.
    """

    @workflow.run
    async def run(self, inp: SalesReportInput) -> None:
        # workflow.now() is the schedule's fire time and replays identically
        week_start, week_end = report_week(workflow.now())
        workflow.logger.info("Reporting %s sales for the week of %s", inp.event, week_start)

        figures = await workflow.execute_activity(
            fetch_sales_figures,
            FetchSalesInput(
                organizer=inp.organizer,
                event=inp.event,
                week_start=week_start,
                week_end=week_end,
            ),
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=RETRY_POLICY,
        )

        await workflow.execute_activity(
            send_discord_webhook,
            SendWebhookInput(
                payload=format_sales_report_embed(figures, week_start, week_end),
                order_code=f"sales report {week_start:%Y-%m-%d}",
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RETRY_POLICY,
        )

        workflow.logger.info("Weekly sales report posted to Discord")
