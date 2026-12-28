# ABOUTME: Tests for the WeeklySalesReportWorkflow and its Temporal schedule.
# Runs the workflow against mocked activities and the schedule against a local dev server.

from __future__ import annotations

import uuid
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from temporalio import activity
from temporalio.client import (
    ScheduleActionStartWorkflow,
    ScheduleOverlapPolicy,
    WorkflowFailureError,
)
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from pretix_discord.models import SendWebhookInput
from sales_report.activities import format_sales_report_embed
from sales_report.config import SCHEDULE_ID, SalesReportSettings
from sales_report.models import (
    FetchSalesInput,
    QuotaCount,
    SalesFigures,
    SalesReportInput,
    SalesTotals,
)
from sales_report.schedule import ensure_sales_report_schedule
from sales_report.workflow import WeeklySalesReportWorkflow

CENTRAL = ZoneInfo("America/Chicago")

FIGURES = SalesFigures(
    event_date="2027-04-16",
    conference=QuotaCount(sold=12, size=275),
    early_bird_individual=QuotaCount(sold=7, size=50),
    early_bird_corporate=QuotaCount(sold=0, size=25),
    tutorials=QuotaCount(sold=20, size=230),
    network_event=QuotaCount(sold=11, size=201),
    appreciation_event=QuotaCount(sold=4, size=75),
    totals=SalesTotals(
        tickets_sold_in_week=11,
        individual_sold=12,
        corporate_sold=0,
        student_sold=0,
        under_18_sold=0,
        ticket_revenue_week="405.00",
        other_revenue_week="40.00",
        ticket_revenue_total="405.00",
        other_revenue_total="40.00",
        fee_revenue_week="0.00",
        fee_revenue_total="0.00",
    ),
)

fetch_calls: list[FetchSalesInput] = []
send_calls: list[SendWebhookInput] = []


@activity.defn(name="fetch_sales_figures")
async def mock_fetch_sales_figures(inp: FetchSalesInput) -> SalesFigures:
    fetch_calls.append(inp)
    return FIGURES


@activity.defn(name="fetch_sales_figures")
async def mock_fetch_missing_quota(inp: FetchSalesInput) -> SalesFigures:
    raise ApplicationError("pretix quota 'Tickets' not found", non_retryable=True)


@activity.defn(name="send_discord_webhook")
async def mock_send_discord_webhook(inp: SendWebhookInput) -> None:
    send_calls.append(inp)


@pytest.fixture(autouse=True)
def _clear_call_logs() -> None:
    fetch_calls.clear()
    send_calls.clear()


class TestWeeklySalesReportWorkflow:
    async def test_reports_the_previous_central_week_to_discord(self) -> None:
        task_queue = str(uuid.uuid4())
        async with await WorkflowEnvironment.start_local() as env:
            async with Worker(
                env.client,
                task_queue=task_queue,
                workflows=[WeeklySalesReportWorkflow],
                activities=[mock_fetch_sales_figures, mock_send_discord_webhook],
            ):
                await env.client.execute_workflow(
                    WeeklySalesReportWorkflow.run,
                    SalesReportInput(organizer="pytexas", event="2027"),
                    id=str(uuid.uuid4()),
                    task_queue=task_queue,
                )

        [fetch] = fetch_calls
        assert (fetch.organizer, fetch.event) == ("pytexas", "2027")
        # A full Monday to Monday week in Central time
        start, end = fetch.week_start.astimezone(CENTRAL), fetch.week_end.astimezone(CENTRAL)
        assert (start.weekday(), start.hour, start.minute) == (0, 0, 0)
        assert (end.date() - start.date()) == timedelta(days=7)
        assert (end.hour, end.minute) == (0, 0)

        [send] = send_calls
        assert send.payload == format_sales_report_embed(FIGURES, fetch.week_start, fetch.week_end)

    async def test_missing_quota_fails_the_run_without_posting(self) -> None:
        task_queue = str(uuid.uuid4())
        async with await WorkflowEnvironment.start_local() as env:
            async with Worker(
                env.client,
                task_queue=task_queue,
                workflows=[WeeklySalesReportWorkflow],
                activities=[mock_fetch_missing_quota, mock_send_discord_webhook],
            ):
                with pytest.raises(WorkflowFailureError) as failure:
                    await env.client.execute_workflow(
                        WeeklySalesReportWorkflow.run,
                        SalesReportInput(organizer="pytexas", event="2027"),
                        id=str(uuid.uuid4()),
                        task_queue=task_queue,
                        # Backstop so a retried non-retryable error fails here instead of hanging
                        execution_timeout=timedelta(seconds=30),
                    )

        assert isinstance(failure.value.cause, ActivityError)
        assert send_calls == []


class TestEnsureSalesReportSchedule:
    async def test_creates_a_monday_9am_central_schedule(self) -> None:
        async with await WorkflowEnvironment.start_local() as env:
            await ensure_sales_report_schedule(
                env.client, task_queue="pretix-discord", settings=SalesReportSettings()
            )
            description = await env.client.get_schedule_handle(SCHEDULE_ID).describe()

        schedule = description.schedule
        assert schedule.spec.time_zone_name == "America/Chicago"
        assert schedule.policy.overlap == ScheduleOverlapPolicy.SKIP
        action = schedule.action
        assert isinstance(action, ScheduleActionStartWorkflow)
        assert action.workflow == "WeeklySalesReportWorkflow"
        assert action.task_queue == "pretix-discord"

        next_run = description.info.next_action_times[0].astimezone(CENTRAL)
        assert (next_run.weekday(), next_run.hour, next_run.minute) == (0, 9, 0)

    async def test_updates_an_existing_schedule_and_keeps_it_paused(self) -> None:
        async with await WorkflowEnvironment.start_local() as env:
            await ensure_sales_report_schedule(
                env.client, task_queue="pretix-discord", settings=SalesReportSettings()
            )
            handle = env.client.get_schedule_handle(SCHEDULE_ID)
            await handle.pause(note="paused by an organizer")

            await ensure_sales_report_schedule(
                env.client,
                task_queue="sales-report-test",
                settings=SalesReportSettings(organizer="pytexas", event="2028"),
            )
            description = await handle.describe()
            action = description.schedule.action
            assert isinstance(action, ScheduleActionStartWorkflow)
            [workflow_input] = await env.client.data_converter.decode(
                action.args,  # describe returns raw payloads
                [SalesReportInput],
            )

        assert action.task_queue == "sales-report-test"
        assert workflow_input == SalesReportInput(organizer="pytexas", event="2028")
        assert description.schedule.state.paused
        assert description.schedule.state.note == "paused by an organizer"
