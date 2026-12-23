# ABOUTME: Creates or updates the Temporal schedule that runs the weekly sales report.
# Called by the worker at startup, so every deploy brings the schedule in line with the code.

from __future__ import annotations

import dataclasses
import logging
from datetime import timedelta

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
    ScheduleUpdate,
    ScheduleUpdateInput,
)

from sales_report.config import (
    REPORT_TIME_ZONE,
    SCHEDULE_CRON,
    SCHEDULE_ID,
    SalesReportSettings,
)
from sales_report.models import SalesReportInput
from sales_report.workflow import WeeklySalesReportWorkflow

logger = logging.getLogger(__name__)


async def ensure_sales_report_schedule(
    client: Client, *, task_queue: str, settings: SalesReportSettings
) -> None:
    """Create the weekly sales report schedule, or update it if it already exists.

    Runs every Monday at 9:00 AM Central. A run still going when the next one is
    due is skipped, and a run missed by more than a day (worker or server down) is
    dropped rather than posted late. Updating keeps the schedule's paused state and
    note, so a restart never unpauses a schedule an organizer paused.

    Args:
        client: Connected Temporal client.
        task_queue: Task queue the scheduled workflows run on.
        settings: The pretix organizer and event to report on.
    """
    schedule = Schedule(
        action=ScheduleActionStartWorkflow(
            WeeklySalesReportWorkflow.run,
            SalesReportInput(organizer=settings.organizer, event=settings.event),
            id=SCHEDULE_ID,
            task_queue=task_queue,
        ),
        spec=ScheduleSpec(cron_expressions=[SCHEDULE_CRON], time_zone_name=REPORT_TIME_ZONE),
        policy=SchedulePolicy(
            overlap=ScheduleOverlapPolicy.SKIP,
            catchup_window=timedelta(days=1),
        ),
    )

    # The updater swaps in this code's schedule but keeps the live paused state and note
    def keep_state(current: ScheduleUpdateInput) -> ScheduleUpdate:
        return ScheduleUpdate(
            schedule=dataclasses.replace(schedule, state=current.description.schedule.state)
        )

    try:
        await client.create_schedule(SCHEDULE_ID, schedule)
    except ScheduleAlreadyRunningError:
        await client.get_schedule_handle(SCHEDULE_ID).update(keep_state)
        logger.info("Updated schedule %s", SCHEDULE_ID)
    else:
        logger.info("Created schedule %s", SCHEDULE_ID)
