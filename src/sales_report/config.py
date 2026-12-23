# ABOUTME: Configuration for the weekly sales report.
# Loads the pretix organizer and event from the environment and names the schedule and quotas.

from __future__ import annotations

import os
from dataclasses import dataclass

# The schedule fires Monday at 9:00 AM Central and reports the Monday to Sunday before it
SCHEDULE_ID = "weekly-sales-report"
SCHEDULE_CRON = "0 9 * * MON"
REPORT_TIME_ZONE = "America/Chicago"

# pretix quota names the report reads; renaming one in pretix fails the report loudly
CONFERENCE_QUOTA = "Tickets"
EARLY_BIRD_INDIVIDUAL_QUOTA = "Individual EB - CAP"
EARLY_BIRD_CORPORATE_QUOTA = "Corporate EB - CAP"
TUTORIALS_QUOTA = "Tutorials"
NETWORK_EVENT_QUOTA = "Network Event"
APPRECIATION_EVENT_QUOTA = "Thank You Event Tickets"

# Regular tickets have no quota of their own (they draw from the Tickets pool)
REGULAR_INDIVIDUAL_ITEMS = (
    "Individual - In Person",
    "Individual - In Person - Tutorials bundle",
)
REGULAR_CORPORATE_ITEMS = (
    "Corporate - In Person",
    "Corporate - In Person - Tutorials bundle",
)


@dataclass(frozen=True)
class SalesReportSettings:
    """Which pretix event the weekly sales report covers."""

    organizer: str = "pytexas"
    event: str = "2027"


def load_sales_report_config() -> SalesReportSettings:
    """Load the sales report's pretix organizer and event from environment variables.

    Both are optional; next year's report is a ``PRETIX_EVENT`` change.

    Returns:
        Settings naming the pretix organizer and event slugs.
    """
    return SalesReportSettings(
        organizer=os.environ.get("PRETIX_ORGANIZER", "pytexas"),
        event=os.environ.get("PRETIX_EVENT", "2027"),
    )
