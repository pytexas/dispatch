# ABOUTME: Data models for the weekly sales report workflow.
# Workflow and activity inputs plus the counts and money totals the report shows.

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class SalesReportInput:
    """Input for the WeeklySalesReportWorkflow, set by the schedule from config."""

    organizer: str
    event: str


@dataclass(frozen=True)
class FetchSalesInput:
    """Input for the fetch_sales_figures activity.

    Attributes:
        organizer: pretix organizer slug.
        event: pretix event slug.
        week_start: Start of the reported week, Monday 00:00 Central, inclusive.
        week_end: End of the reported week, the next Monday 00:00 Central, exclusive.
    """

    organizer: str
    event: str
    week_start: datetime
    week_end: datetime


@dataclass(frozen=True)
class QuotaCount:
    """Paid positions against a pretix quota.

    Attributes:
        sold: Paid positions counted against the quota ($0 tickets included).
        size: The quota's size, or None for an unlimited quota.
    """

    sold: int
    size: int | None

    def __str__(self) -> str:
        """Show the count as ``sold/size``, e.g. ``12/50``."""
        return f"{self.sold}/{self.size if self.size is not None else 'unlimited'}"


@dataclass(frozen=True)
class SalesTotals:
    """Counts and money summed from paid orders.

    Money is a decimal string such as ``"1235.00"``, so the activity result stays
    exact through Temporal's JSON payloads. Every field is a count or a sum: no
    names or emails reach workflow history.

    Attributes:
        tickets_sold_in_week: Conference tickets (Tickets quota items) paid in the week.
        regular_individual_sold: Regular individual tickets paid so far.
        regular_corporate_sold: Regular corporate tickets paid so far.
        ticket_revenue_week: Admission item revenue paid in the week.
        other_revenue_week: Donation and merch revenue paid in the week.
        ticket_revenue_total: Admission item revenue paid so far.
        other_revenue_total: Donation and merch revenue paid so far.
        fee_revenue_week: Order fees (service, payment, shipping) paid in the week.
        fee_revenue_total: Order fees paid so far.
        other_tickets_sold: Conference tickets paid so far that are neither early
            bird nor regular (Student, Organizer, Sponsor, ...), by ticket type.
            Defaults to empty so older workflow histories still decode.
    """

    tickets_sold_in_week: int
    regular_individual_sold: int
    regular_corporate_sold: int
    ticket_revenue_week: str
    other_revenue_week: str
    ticket_revenue_total: str
    other_revenue_total: str
    fee_revenue_week: str
    fee_revenue_total: str
    other_tickets_sold: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SalesFigures:
    """Everything the weekly sales report shows, as returned by fetch_sales_figures.

    Attributes:
        event_date: The event's first day in Central time, ISO format.
        conference: The shared Tickets pool.
        early_bird_individual: The individual early bird cap.
        early_bird_corporate: The corporate early bird cap.
        tutorials: The tutorials quota.
        network_event: The network event quota.
        appreciation_event: The appreciation (thank you) event quota.
        totals: Counts and money from paid orders.
    """

    event_date: str
    conference: QuotaCount
    early_bird_individual: QuotaCount
    early_bird_corporate: QuotaCount
    tutorials: QuotaCount
    network_event: QuotaCount
    appreciation_event: QuotaCount
    totals: SalesTotals
