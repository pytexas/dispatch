# ABOUTME: Activity and pure helpers for the weekly sales report.
# Reads quotas, items, and paid orders from pretix and formats the Discord embed.

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any  # noqa: F401 - needed for raw JSON dict types
from zoneinfo import ZoneInfo

import httpx
from temporalio import activity
from temporalio.exceptions import ApplicationError

from pretix_discord.config import load_config
from pretix_discord.models import DiscordEmbed, DiscordField, DiscordFooter, DiscordPayload
from sales_report.config import (
    APPRECIATION_EVENT_QUOTA,
    CONFERENCE_QUOTA,
    CORPORATE_ITEMS,
    EARLY_BIRD_CORPORATE_QUOTA,
    EARLY_BIRD_INDIVIDUAL_QUOTA,
    NETWORK_EVENT_QUOTA,
    REPORT_TIME_ZONE,
    STUDENT_ITEMS,
    TUTORIALS_QUOTA,
    UNDER_18_ITEMS,
)
from sales_report.models import FetchSalesInput, QuotaCount, SalesFigures, SalesTotals

EMBED_COLOR = 0xF1C40F  # gold, so the report stands out from the green order posts
REPORT_USERNAME = "PyTexas Sales Report"
FOOTER_TEXT = (
    "Individual includes Friends of PyTexas, Speakers, Sponsors, and Organizer tickets\n"
    "pretix: paid orders only"
)


def report_week(now: datetime) -> tuple[datetime, datetime]:
    """Return the most recent full Monday to Sunday week before ``now``, in Central time.

    Args:
        now: The current time, timezone-aware (the workflow passes ``workflow.now()``).

    Returns:
        The week's start (Monday 00:00 Central, inclusive) and end (the following
        Monday 00:00 Central, exclusive). A week that crosses a DST change is an
        hour shorter or longer than seven days.
    """
    central = ZoneInfo(REPORT_TIME_ZONE)
    today = now.astimezone(central).date()
    this_monday = today - timedelta(days=today.weekday())

    # Build both ends from calendar dates so each gets its own UTC offset
    week_start = datetime.combine(this_monday - timedelta(days=7), time(), tzinfo=central)
    week_end = datetime.combine(this_monday, time(), tzinfo=central)
    return week_start, week_end


def find_quota(
    quotas: Sequence[Mapping[str, Any]],  # Any: raw JSON input
    name: str,
) -> Mapping[str, Any]:  # Any: raw JSON output
    """Find a pretix quota by its name.

    Args:
        quotas: Quota dicts from the pretix quotas API endpoint.
        name: The quota's exact name.

    Returns:
        The matching quota dict.

    Raises:
        ApplicationError: Non-retryable, if no quota has that name; a renamed quota
            needs a code or pretix fix, not a day of retries.
    """
    for quota in quotas:
        if quota["name"] == name:
            return quota
    known = ", ".join(sorted(str(quota["name"]) for quota in quotas))
    raise ApplicationError(
        f"pretix quota {name!r} not found (quotas: {known})",
        type="QuotaNotFound",
        non_retryable=True,
    )


def find_item_ids(
    items: Sequence[Mapping[str, Any]],  # Any: raw JSON input
    names: Collection[str],
) -> set[int]:
    """Find pretix item IDs by their English names.

    Args:
        items: Item dicts from the pretix items API endpoint.
        names: The exact English item names to look up.

    Returns:
        The IDs of the named items.

    Raises:
        ApplicationError: Non-retryable, if any name matches no item.
    """
    ids_by_name = {item["name"].get("en"): item["id"] for item in items}
    missing = [name for name in names if name not in ids_by_name]
    if missing:
        raise ApplicationError(
            f"pretix items not found: {', '.join(missing)}",
            type="ItemNotFound",
            non_retryable=True,
        )
    return {ids_by_name[name] for name in names}


def paid_at(order: Mapping[str, Any]) -> datetime:  # Any: raw JSON input
    """Return when a paid order's money arrived.

    pretix's order-level ``payment_date`` is a bare date in UTC, which can land on
    the wrong Central day, so this reads the payments' full timestamps instead.

    Args:
        order: Order dict from the pretix orders API endpoint.

    Returns:
        The latest confirmed payment's time, or the order's creation time when it
        has no confirmed payment.
    """
    confirmed = [
        datetime.fromisoformat(payment["payment_date"])
        for payment in order.get("payments", [])
        if payment.get("state") == "confirmed" and payment.get("payment_date")
    ]
    return max(confirmed, default=datetime.fromisoformat(order["datetime"]))


def summarize_orders(
    orders: Sequence[Mapping[str, Any]],  # Any: raw JSON input
    *,
    admission_item_ids: Collection[int],
    conference_item_ids: Collection[int],
    corporate_ids: Collection[int],
    student_ids: Collection[int],
    under_18_ids: Collection[int],
    week_start: datetime,
    week_end: datetime,
) -> SalesTotals:
    """Sum ticket counts and revenue from pretix orders.

    Gross revenue: every paid order's positions and order fees, with nothing
    subtracted for refunds or payment processing. Canceled orders, positions, and
    fees are skipped. A position is a ticket when its item is an admission item
    (conference, tutorials, events); anything else is donations and merch.

    Args:
        orders: Order dicts from the pretix orders API endpoint.
        admission_item_ids: IDs of admission items.
        conference_item_ids: IDs of the items in the Tickets quota.
        corporate_ids: IDs of the corporate ticket items.
        student_ids: IDs of the student ticket items.
        under_18_ids: IDs of the under 18 ticket items.
        week_start: Start of the reported week, inclusive.
        week_end: End of the reported week, exclusive.

    Returns:
        Counts and decimal-string money totals for the week and so far.
    """
    ticket_week = other_week = ticket_total = other_total = Decimal("0.00")
    fee_week = fee_total = Decimal("0.00")
    tickets_sold_in_week = individual = corporate = student = under_18 = 0

    for order in orders:
        if order["status"] != "p":
            continue
        in_week = week_start <= paid_at(order) < week_end

        for position in order["positions"]:
            if position.get("canceled"):
                continue
            item_id = position["item"]
            price = Decimal(position["price"])

            # Money, split by the admission flag
            if item_id in admission_item_ids:
                ticket_total += price
                if in_week:
                    ticket_week += price
            else:
                other_total += price
                if in_week:
                    other_week += price

            # Counts, $0 tickets included
            if item_id not in conference_item_ids:
                continue
            if in_week:
                tickets_sold_in_week += 1
            if item_id in corporate_ids:
                corporate += 1
            elif item_id in student_ids:
                student += 1
            elif item_id in under_18_ids:
                under_18 += 1
            else:
                individual += 1

        for fee in order.get("fees", []):
            if fee.get("canceled"):
                continue
            fee_total += Decimal(fee["value"])
            if in_week:
                fee_week += Decimal(fee["value"])

    return SalesTotals(
        tickets_sold_in_week=tickets_sold_in_week,
        individual_sold=individual,
        corporate_sold=corporate,
        student_sold=student,
        under_18_sold=under_18,
        ticket_revenue_week=str(ticket_week),
        other_revenue_week=str(other_week),
        ticket_revenue_total=str(ticket_total),
        other_revenue_total=str(other_total),
        fee_revenue_week=str(fee_week),
        fee_revenue_total=str(fee_total),
    )


def _money_line(tickets: str, other: str, fees: str) -> str:
    """Format gross revenue followed by the parts that add up to it.

    The total leads because it is what pretix shows as revenue. Fees are listed
    only when there are any, so the parts shown always sum to the total.

    Args:
        tickets: Ticket revenue as a decimal string.
        other: Donations and merch revenue as a decimal string.
        fees: Order fee revenue as a decimal string.

    Returns:
        A line such as ``$525.00 (Tickets $485.00 | Donations and merch $40.00)``.
    """
    ticket_amount, other_amount, fee_amount = Decimal(tickets), Decimal(other), Decimal(fees)
    parts = [f"Tickets ${ticket_amount:,.2f}", f"Donations and merch ${other_amount:,.2f}"]
    if fee_amount:
        parts.append(f"Fees ${fee_amount:,.2f}")
    return f"${ticket_amount + other_amount + fee_amount:,.2f} ({' | '.join(parts)})"


def format_sales_report_embed(
    figures: SalesFigures, week_start: datetime, week_end: datetime
) -> DiscordPayload:
    """Format the weekly sales figures into a Discord webhook payload.

    Args:
        figures: The figures fetched from pretix.
        week_start: Start of the reported week (Monday 00:00 Central).
        week_end: End of the reported week (the next Monday 00:00 Central), which is
            also the day the report runs.

    Returns:
        Discord webhook payload with its own username and color, so it does not
        blend in with the order posts.
    """
    last_day = week_end - timedelta(days=1)
    days_until_event = (date.fromisoformat(figures.event_date) - week_end.date()).days
    totals = figures.totals
    ticket_word = "ticket" if totals.tickets_sold_in_week == 1 else "tickets"

    fields = [
        DiscordField(
            name="Early bird",
            value=(
                f"Individual: {figures.early_bird_individual}\n"
                f"Corporate: {figures.early_bird_corporate}"
            ),
            inline=True,
        ),
        DiscordField(
            name="Tickets sold",
            value=(
                f"Individual: {totals.individual_sold}\n"
                f"Corporate: {totals.corporate_sold}\n"
                f"Student: {totals.student_sold}\n"
                f"Under 18: {totals.under_18_sold}"
            ),
            inline=True,
        ),
        DiscordField(
            name="Events",
            value=(
                f"Tutorials: {figures.tutorials}\n"
                f"Network Event: {figures.network_event}\n"
                f"Appreciation: {figures.appreciation_event}"
            ),
            inline=True,
        ),
        DiscordField(
            name="Sold last week",
            value=f"{totals.tickets_sold_in_week} conference {ticket_word}",
        ),
        DiscordField(
            name="Money last week",
            value=_money_line(
                totals.ticket_revenue_week, totals.other_revenue_week, totals.fee_revenue_week
            ),
            inline=True,
        ),
        DiscordField(
            name="Money so far",
            value=_money_line(
                totals.ticket_revenue_total, totals.other_revenue_total, totals.fee_revenue_total
            ),
            inline=True,
        ),
    ]

    embed = DiscordEmbed(
        title=(
            f"Weekly ticket sales: {week_start:%b} {week_start.day} "
            f"to {last_day:%b} {last_day.day}"
        ),
        description=(
            f"Conference tickets: {figures.conference}\nDays until conference: {days_until_event}"
        ),
        color=EMBED_COLOR,
        fields=fields,
        footer=DiscordFooter(text=FOOTER_TEXT),
    )
    return DiscordPayload(username=REPORT_USERNAME, embeds=[embed])


async def _get_all_results(
    client: httpx.AsyncClient,
    url: str,
    headers: Mapping[str, str],
    params: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:  # Any: raw JSON output
    """Read every page of a pretix list endpoint.

    Args:
        client: Shared httpx async client.
        url: The list endpoint's URL.
        headers: Authorization headers.
        params: Query parameters for the first page; later pages carry them in
            pretix's ``next`` URL.

    Returns:
        The ``results`` of every page, in order.

    Raises:
        httpx.HTTPStatusError: If pretix returns a non-2xx response.
    """
    results: list[dict[str, Any]] = []
    next_url: str | None = url
    while next_url is not None:
        response = await client.get(next_url, headers=headers, params=params)
        response.raise_for_status()
        page = response.json()
        results.extend(page["results"])
        next_url, params = page.get("next"), None
    return results


@activity.defn
async def fetch_sales_figures(inp: FetchSalesInput) -> SalesFigures:
    """Read quotas, items, and paid orders from pretix and total them for the report.

    Read-only: every call is a GET.

    Args:
        inp: The pretix event and the week to report.

    Returns:
        Counts and money totals; no names or emails.

    Raises:
        ApplicationError: Non-retryable, if a named quota or item is missing.
        httpx.HTTPStatusError: If pretix returns a non-2xx response.
    """
    config = load_config()
    base = f"{config.pretix_base_url}/organizers/{inp.organizer}/events/{inp.event}"
    headers = {"Authorization": f"Token {config.pretix_api_token}"}
    activity.logger.info("Fetching sales figures for %s/%s", inp.organizer, inp.event)

    async with httpx.AsyncClient(timeout=30) as client:
        event_response, items, quotas = await asyncio.gather(
            client.get(f"{base}/", headers=headers),
            _get_all_results(client, f"{base}/items/", headers),
            _get_all_results(client, f"{base}/quotas/", headers),
        )
        event_response.raise_for_status()
        event = event_response.json()

        # Look up every quota first so a missing one fails before any more requests
        quota_names = (
            CONFERENCE_QUOTA,
            EARLY_BIRD_INDIVIDUAL_QUOTA,
            EARLY_BIRD_CORPORATE_QUOTA,
            TUTORIALS_QUOTA,
            NETWORK_EVENT_QUOTA,
            APPRECIATION_EVENT_QUOTA,
        )
        named_quotas = {name: find_quota(quotas, name) for name in quota_names}
        corporate_ids = find_item_ids(items, CORPORATE_ITEMS)
        student_ids = find_item_ids(items, STUDENT_ITEMS)
        under_18_ids = find_item_ids(items, UNDER_18_ITEMS)

        # Paid counts per quota ($0 tickets included), alongside every paid live order
        availability_responses, orders = await asyncio.gather(
            asyncio.gather(
                *(
                    client.get(f"{base}/quotas/{quota['id']}/availability/", headers=headers)
                    for quota in named_quotas.values()
                )
            ),
            _get_all_results(
                client, f"{base}/orders/", headers, {"status": "p", "testmode": "false"}
            ),
        )

    counts: dict[str, QuotaCount] = {}
    for (name, quota), response in zip(named_quotas.items(), availability_responses, strict=True):
        response.raise_for_status()
        counts[name] = QuotaCount(sold=response.json()["paid_orders"], size=quota["size"])

    totals = summarize_orders(
        orders,
        admission_item_ids={item["id"] for item in items if item["admission"]},
        conference_item_ids=set(named_quotas[CONFERENCE_QUOTA]["items"]),
        corporate_ids=corporate_ids,
        student_ids=student_ids,
        under_18_ids=under_18_ids,
        week_start=inp.week_start,
        week_end=inp.week_end,
    )
    event_start = datetime.fromisoformat(event["date_from"]).astimezone(ZoneInfo(REPORT_TIME_ZONE))

    activity.logger.info("Fetched sales figures from %d paid orders", len(orders))
    return SalesFigures(
        event_date=event_start.date().isoformat(),
        conference=counts[CONFERENCE_QUOTA],
        early_bird_individual=counts[EARLY_BIRD_INDIVIDUAL_QUOTA],
        early_bird_corporate=counts[EARLY_BIRD_CORPORATE_QUOTA],
        tutorials=counts[TUTORIALS_QUOTA],
        network_event=counts[NETWORK_EVENT_QUOTA],
        appreciation_event=counts[APPRECIATION_EVENT_QUOTA],
        totals=totals,
    )
