# ABOUTME: Tests for the weekly sales report's pretix math, embed, and fetch activity.
# Covers the Central-time week window, quota lookup, ticket/merch split, and revenue sums.

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from temporalio.exceptions import ApplicationError

from sales_report.activities import (
    fetch_sales_figures,
    find_item_ids,
    find_quota,
    format_sales_report_embed,
    paid_at,
    report_week,
    summarize_orders,
)
from sales_report.config import load_sales_report_config
from sales_report.models import FetchSalesInput, QuotaCount, SalesFigures, SalesTotals

CENTRAL = ZoneInfo("America/Chicago")
BASE = "https://pretix.eu/api/v1/organizers/pytexas/events/2027"
ENV = {
    "PRETIX_API_TOKEN": "token-abc",
    "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
}

# The week of Dec 14 to Dec 20, 2026, as the workflow hands it to the activity
WEEK_START = datetime(2026, 12, 14, tzinfo=CENTRAL)
WEEK_END = datetime(2026, 12, 21, tzinfo=CENTRAL)

# Item IDs used by the order fixtures
CONFERENCE = 1  # admission, in the Tickets quota
TUTORIAL = 2  # admission, outside the Tickets quota
DONATION = 3  # not admission
PINS = 4  # not admission


def _order(
    *,
    paid: str | None,
    positions: Sequence[tuple[int, str]],
    created: str = "2026-12-01T12:00:00+00:00",
    status: str = "p",
) -> dict[str, object]:
    """Build a pretix order with (item ID, price) positions and one confirmed payment."""
    payments = [] if paid is None else [{"state": "confirmed", "payment_date": paid}]
    return {
        "code": "ABCDE",
        "status": status,
        "datetime": created,
        "payments": payments,
        "positions": [
            {"id": index, "item": item_id, "price": price, "canceled": False}
            for index, (item_id, price) in enumerate(positions)
        ],
    }


def _summarize(orders: Sequence[Mapping[str, object]]) -> SalesTotals:
    return summarize_orders(
        orders,
        admission_item_ids={CONFERENCE, TUTORIAL},
        conference_item_ids={CONFERENCE},
        regular_individual_ids=set(),
        regular_corporate_ids=set(),
        week_start=WEEK_START,
        week_end=WEEK_END,
    )


class TestReportWeek:
    def test_monday_morning_run_reports_the_previous_week(self) -> None:
        # Monday Dec 21, 2026 at 9:00 AM Central is 15:00 UTC
        start, end = report_week(datetime(2026, 12, 21, 15, 0, tzinfo=UTC))

        assert start == datetime(2026, 12, 14, tzinfo=CENTRAL)
        assert end == datetime(2026, 12, 21, tzinfo=CENTRAL)

    def test_sunday_night_central_is_not_yet_the_new_week(self) -> None:
        # Sunday Dec 20 at 11 PM Central is already Monday in UTC
        start, end = report_week(datetime(2026, 12, 21, 5, 0, tzinfo=UTC))

        assert start == datetime(2026, 12, 7, tzinfo=CENTRAL)
        assert end == datetime(2026, 12, 14, tzinfo=CENTRAL)

    def test_week_that_springs_forward_is_an_hour_short(self) -> None:
        # DST starts Sunday Mar 14, 2027; Monday Mar 15 at 9:00 AM CDT is 14:00 UTC
        start, end = report_week(datetime(2027, 3, 15, 14, 0, tzinfo=UTC))

        assert start == datetime(2027, 3, 8, 6, 0, tzinfo=UTC)
        assert end == datetime(2027, 3, 15, 5, 0, tzinfo=UTC)
        elapsed = end.astimezone(UTC) - start.astimezone(UTC)
        assert elapsed == timedelta(days=7) - timedelta(hours=1)

    def test_week_that_falls_back_is_an_hour_long(self) -> None:
        # DST ends Sunday Nov 1, 2026; Monday Nov 2 at 9:00 AM CST is 15:00 UTC
        start, end = report_week(datetime(2026, 11, 2, 15, 0, tzinfo=UTC))

        assert start == datetime(2026, 10, 26, 5, 0, tzinfo=UTC)
        assert end == datetime(2026, 11, 2, 6, 0, tzinfo=UTC)
        elapsed = end.astimezone(UTC) - start.astimezone(UTC)
        assert elapsed == timedelta(days=7) + timedelta(hours=1)


class TestFindQuota:
    QUOTAS = [
        {"id": 10, "name": "Tickets", "size": 275, "items": [1]},
        {"id": 11, "name": "Tutorials", "size": 230, "items": [2]},
    ]

    def test_finds_a_quota_by_name(self) -> None:
        assert find_quota(self.QUOTAS, "Tutorials")["id"] == 11

    def test_missing_quota_is_a_non_retryable_error_naming_it(self) -> None:
        with pytest.raises(ApplicationError, match="Network Event") as error:
            find_quota(self.QUOTAS, "Network Event")

        assert error.value.non_retryable


class TestFindItemIds:
    ITEMS = [
        {"id": 1, "name": {"en": "Individual - In Person"}},
        {"id": 2, "name": {"en": "Individual - In Person - Tutorials bundle"}},
        {"id": 3, "name": {"en": "Donation"}},
    ]

    def test_finds_items_by_english_name(self) -> None:
        names = ("Individual - In Person", "Individual - In Person - Tutorials bundle")
        assert find_item_ids(self.ITEMS, names) == {1, 2}

    def test_missing_item_is_a_non_retryable_error_naming_it(self) -> None:
        with pytest.raises(ApplicationError, match="Corporate - In Person") as error:
            find_item_ids(self.ITEMS, ("Donation", "Corporate - In Person"))

        assert error.value.non_retryable


class TestPaidAt:
    def test_uses_the_confirmed_payment_date(self) -> None:
        order = _order(
            created="2026-12-10T12:00:00+00:00",
            paid="2026-12-15T02:00:00+00:00",
            positions=[],
        )

        assert paid_at(order) == datetime(2026, 12, 15, 2, 0, tzinfo=UTC)

    def test_uses_the_latest_of_several_confirmed_payments(self) -> None:
        order = _order(paid="2026-12-15T02:00:00+00:00", positions=[])
        order["payments"] = [
            {"state": "confirmed", "payment_date": "2026-12-16T02:00:00+00:00"},
            {"state": "refunded", "payment_date": "2026-12-19T02:00:00+00:00"},
            {"state": "confirmed", "payment_date": "2026-12-15T02:00:00+00:00"},
        ]

        assert paid_at(order) == datetime(2026, 12, 16, 2, 0, tzinfo=UTC)

    def test_falls_back_to_the_order_date_without_a_confirmed_payment(self) -> None:
        order = _order(created="2026-12-10T12:00:00+00:00", paid=None, positions=[])

        assert paid_at(order) == datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


class TestSummarizeOrders:
    def test_splits_tickets_from_donations_and_merch_by_admission(self) -> None:
        order = _order(
            paid="2026-12-16T18:00:00+00:00",
            positions=[(CONFERENCE, "85.00"), (TUTORIAL, "50.00"), (DONATION, "10.00")],
        )

        totals = _summarize([order])

        assert totals.ticket_revenue_week == "135.00"
        assert totals.other_revenue_week == "10.00"

    def test_sums_money_as_decimal_without_float_drift(self) -> None:
        orders = [
            _order(paid="2026-12-16T18:00:00+00:00", positions=[(DONATION, "0.10")])
            for _ in range(3)
        ]

        assert _summarize(orders).other_revenue_week == "0.30"

    def test_week_counts_only_orders_paid_inside_the_central_week(self) -> None:
        orders = [
            # Sunday Dec 13, 11:30 PM Central: the week before
            _order(paid="2026-12-14T05:30:00+00:00", positions=[(CONFERENCE, "99.00")]),
            # Monday Dec 14, 12:30 AM Central: first thing in the week
            _order(paid="2026-12-14T06:30:00+00:00", positions=[(CONFERENCE, "85.00")]),
            # Sunday Dec 20, 11:30 PM Central: last thing in the week
            _order(paid="2026-12-21T05:30:00+00:00", positions=[(PINS, "10.00")]),
            # Monday Dec 21, 12:30 AM Central: the next week
            _order(paid="2026-12-21T06:30:00+00:00", positions=[(PINS, "5.00")]),
        ]

        totals = _summarize(orders)

        assert totals.ticket_revenue_week == "85.00"
        assert totals.other_revenue_week == "10.00"
        assert totals.ticket_revenue_total == "184.00"
        assert totals.other_revenue_total == "15.00"

    def test_counts_conference_tickets_sold_in_the_week_with_comps(self) -> None:
        orders = [
            _order(
                paid="2026-12-16T18:00:00+00:00",
                positions=[(CONFERENCE, "85.00"), (TUTORIAL, "0.00"), (CONFERENCE, "0.00")],
            ),
            _order(paid="2026-12-01T18:00:00+00:00", positions=[(CONFERENCE, "85.00")]),
        ]

        totals = _summarize(orders)

        assert totals.tickets_sold_in_week == 2
        assert totals.comps_in_week == 1

    def test_skips_canceled_positions_and_unpaid_orders(self) -> None:
        refunded_ticket = _order(
            paid="2026-12-16T18:00:00+00:00",
            positions=[(CONFERENCE, "85.00"), (DONATION, "10.00")],
        )
        positions = refunded_ticket["positions"]
        assert isinstance(positions, list)
        positions[0]["canceled"] = True
        pending = _order(
            paid=None,
            status="n",
            positions=[(CONFERENCE, "85.00")],
            created=WEEK_START.isoformat(),
        )

        totals = _summarize([refunded_ticket, pending])

        assert totals.ticket_revenue_total == "0.00"
        assert totals.other_revenue_total == "10.00"
        assert totals.tickets_sold_in_week == 0

    def test_counts_regular_individual_and_corporate_sold_so_far(self) -> None:
        orders = [
            _order(paid="2026-12-01T18:00:00+00:00", positions=[(5, "99.00"), (6, "399.00")]),
            _order(paid="2026-12-16T18:00:00+00:00", positions=[(5, "99.00"), (7, "449.00")]),
        ]

        totals = summarize_orders(
            orders,
            admission_item_ids={5, 6, 7},
            conference_item_ids={5, 6, 7},
            regular_individual_ids={5},
            regular_corporate_ids={6, 7},
            week_start=WEEK_START,
            week_end=WEEK_END,
        )

        assert totals.regular_individual_sold == 2
        assert totals.regular_corporate_sold == 2


def _figures() -> SalesFigures:
    return SalesFigures(
        event_name="PyTexas 2027",
        event_date="2027-04-16",
        conference=QuotaCount(sold=12, size=275),
        early_bird_individual=QuotaCount(sold=7, size=50),
        early_bird_corporate=QuotaCount(sold=0, size=25),
        tutorials=QuotaCount(sold=20, size=230),
        network_event=QuotaCount(sold=11, size=201),
        appreciation_event=QuotaCount(sold=4, size=75),
        totals=SalesTotals(
            tickets_sold_in_week=11,
            comps_in_week=6,
            regular_individual_sold=0,
            regular_corporate_sold=1,
            ticket_revenue_week="1235.00",
            other_revenue_week="40.00",
            ticket_revenue_total="2470.50",
            other_revenue_total="1040.00",
        ),
    )


class TestFormatSalesReportEmbed:
    def _embed_fields(self) -> dict[str, str]:
        payload = format_sales_report_embed(_figures(), WEEK_START, WEEK_END)
        return {field.name: field.value for field in payload.embeds[0].fields}

    def test_title_names_the_monday_to_sunday_range(self) -> None:
        payload = format_sales_report_embed(_figures(), WEEK_START, WEEK_END)

        assert payload.embeds[0].title == "Weekly ticket sales: Dec 14 to Dec 20"

    def test_stands_apart_from_order_posts(self) -> None:
        payload = format_sales_report_embed(_figures(), WEEK_START, WEEK_END)

        assert payload.username == "PyTexas Sales Report"
        assert payload.embeds[0].color == 0xF1C40F

    def test_headline_shows_the_pool_and_days_until_the_event(self) -> None:
        payload = format_sales_report_embed(_figures(), WEEK_START, WEEK_END)

        # Dec 21, 2026 to Apr 16, 2027 is 116 days
        assert payload.embeds[0].description == (
            "Conference tickets: 12/275\n116 days until PyTexas 2027"
        )

    def test_quota_lines_show_sold_over_size(self) -> None:
        fields = self._embed_fields()

        assert fields["Early bird"] == "Individual: 7/50\nCorporate: 0/25"
        assert fields["Events"] == "Tutorials: 20/230\nNetwork Event: 11/201\nAppreciation: 4/75"

    def test_regular_lines_have_no_quota(self) -> None:
        assert self._embed_fields()["Regular"] == "Individual: 0 sold\nCorporate: 1 sold"

    def test_week_and_running_totals_in_dollars(self) -> None:
        fields = self._embed_fields()

        assert fields["Sold last week"] == "11 conference tickets (6 comped)"
        assert fields["Money last week"] == "Tickets: $1,235.00\nDonations and merch: $40.00"
        assert fields["Money so far"] == "Tickets: $2,470.50\nDonations and merch: $1,040.00"

    def test_serializes_the_description_for_discord(self) -> None:
        payload = format_sales_report_embed(_figures(), WEEK_START, WEEK_END)

        embed = payload.to_dict()["embeds"][0]

        assert embed["description"].startswith("Conference tickets: 12/275")


class TestLoadSalesReportConfig:
    def test_defaults_to_the_2027_pytexas_event(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = load_sales_report_config()

        assert settings.organizer == "pytexas"
        assert settings.event == "2027"

    def test_reads_organizer_and_event_from_env(self) -> None:
        env = {"PRETIX_ORGANIZER": "pytexas-test", "PRETIX_EVENT": "2028"}
        with patch.dict(os.environ, env, clear=True):
            settings = load_sales_report_config()

        assert settings.organizer == "pytexas-test"
        assert settings.event == "2028"


QUOTAS = [
    {"id": 100, "name": "Tickets", "size": 275, "items": [CONFERENCE, 20, 21, 30, 31]},
    {"id": 101, "name": "Individual EB - CAP", "size": 50, "items": [CONFERENCE]},
    {"id": 102, "name": "Corporate EB - CAP", "size": 25, "items": []},
    {"id": 103, "name": "Tutorials", "size": 230, "items": [TUTORIAL]},
    {"id": 104, "name": "Network Event", "size": 201, "items": []},
    {"id": 105, "name": "Thank You Event Tickets", "size": 75, "items": []},
    {"id": 106, "name": "Enamel Pins", "size": 250, "items": [PINS]},
]
ITEMS = [
    {"id": CONFERENCE, "name": {"en": "Individual Early Bird - In Person"}, "admission": True},
    {"id": TUTORIAL, "name": {"en": "Tutorials"}, "admission": True},
    {"id": DONATION, "name": {"en": "Donation"}, "admission": False},
    {"id": PINS, "name": {"en": "Enamel Pins"}, "admission": False},
    {"id": 20, "name": {"en": "Individual - In Person"}, "admission": True},
    {"id": 21, "name": {"en": "Individual - In Person - Tutorials bundle"}, "admission": True},
    {"id": 30, "name": {"en": "Corporate - In Person"}, "admission": True},
    {"id": 31, "name": {"en": "Corporate - In Person - Tutorials bundle"}, "admission": True},
]


def _page(
    results: Sequence[Mapping[str, object]], next_url: str | None = None
) -> dict[str, object]:
    return {"count": len(results), "next": next_url, "results": list(results)}


def _mock_pretix(orders_pages: Sequence[dict[str, object]]) -> respx.Route:
    """Mock every pretix endpoint the activity reads; return the orders route."""
    respx.get(f"{BASE}/").mock(
        return_value=httpx.Response(
            200,
            json={"name": {"en": "PyTexas 2027"}, "date_from": "2027-04-16T14:00:00+02:00"},
        )
    )
    respx.get(f"{BASE}/items/").mock(return_value=httpx.Response(200, json=_page(ITEMS)))
    respx.get(f"{BASE}/quotas/").mock(return_value=httpx.Response(200, json=_page(QUOTAS)))
    for quota in QUOTAS:
        respx.get(f"{BASE}/quotas/{quota['id']}/availability/").mock(
            return_value=httpx.Response(
                200, json={"paid_orders": int(str(quota["id"])) - 100, "pending_orders": 9}
            )
        )
    return respx.get(f"{BASE}/orders/").mock(
        side_effect=[httpx.Response(200, json=page) for page in orders_pages]
    )


class TestFetchSalesFigures:
    INPUT = FetchSalesInput(
        organizer="pytexas", event="2027", week_start=WEEK_START, week_end=WEEK_END
    )

    @respx.mock
    async def test_builds_figures_from_quotas_items_and_paid_orders(self) -> None:
        week_order = _order(
            paid="2026-12-16T18:00:00+00:00",
            positions=[(CONFERENCE, "85.00"), (DONATION, "10.00"), (20, "99.00")],
        )
        old_order = _order(paid="2026-11-16T18:00:00+00:00", positions=[(30, "399.00")])
        orders_route = _mock_pretix(
            [_page([week_order], next_url=f"{BASE}/orders/?page=2"), _page([old_order])]
        )

        with patch.dict(os.environ, ENV, clear=True):
            figures = await fetch_sales_figures(self.INPUT)

        assert figures.event_name == "PyTexas 2027"
        assert figures.event_date == "2027-04-16"
        # Sold is the quota's paid count; the mock sets it to the quota ID minus 100
        assert figures.conference == QuotaCount(sold=0, size=275)
        assert figures.early_bird_individual == QuotaCount(sold=1, size=50)
        assert figures.early_bird_corporate == QuotaCount(sold=2, size=25)
        assert figures.tutorials == QuotaCount(sold=3, size=230)
        assert figures.network_event == QuotaCount(sold=4, size=201)
        assert figures.appreciation_event == QuotaCount(sold=5, size=75)
        assert figures.totals == SalesTotals(
            tickets_sold_in_week=2,
            comps_in_week=0,
            regular_individual_sold=1,
            regular_corporate_sold=1,
            ticket_revenue_week="184.00",
            other_revenue_week="10.00",
            ticket_revenue_total="583.00",
            other_revenue_total="10.00",
        )
        # Only paid, live orders are read, and the second page is followed
        first_request = orders_route.calls[0].request
        assert first_request.url.params["status"] == "p"
        assert first_request.url.params["testmode"] == "false"
        assert str(orders_route.calls[1].request.url) == f"{BASE}/orders/?page=2"

    @respx.mock
    async def test_missing_quota_fails_without_retrying(self) -> None:
        _mock_pretix([_page([])])
        respx.get(f"{BASE}/quotas/").mock(return_value=httpx.Response(200, json=_page(QUOTAS[1:])))

        with patch.dict(os.environ, ENV, clear=True):
            with pytest.raises(ApplicationError, match="Tickets") as error:
                await fetch_sales_figures(self.INPUT)

        assert error.value.non_retryable

    @respx.mock
    async def test_raises_on_pretix_errors(self) -> None:
        _mock_pretix([_page([])])
        respx.get(f"{BASE}/items/").mock(return_value=httpx.Response(500))

        with patch.dict(os.environ, ENV, clear=True):
            with pytest.raises(httpx.HTTPStatusError):
                await fetch_sales_figures(self.INPUT)
