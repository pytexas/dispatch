# ABOUTME: Tests for the pretix API client module.
# Covers order parsing logic and the fetch_pretix_order Temporal activity.

from __future__ import annotations

import dataclasses
import os
from collections.abc import Mapping, Sequence
from unittest.mock import patch

import httpx
import pytest
import respx
from temporalio.converter import DataConverter

from pretix_discord.models import FetchOrderInput, PretixOrder
from pretix_discord.pretix_activities import (
    _build_item_lookups,
    fetch_pretix_order,
    parse_pretix_order,
)


def _make_order_response(
    *,
    code: str = "T0AF2",
    total: str = "99.00",
    event: str = "pytexas-2025",
    positions: Sequence[Mapping[str, object]] | None = None,
    invoice_address: dict[str, object] | None = None,
) -> dict[str, object]:
    """Build a realistic pretix order API response dict.

    Matches the real pretix API shape: item/variation are IDs, not names,
    and the buyer's email sits beside the attendee data the parser reads.
    """
    if positions is None:
        positions = [
            {
                "id": 1,
                "item": 100,
                "variation": None,
                "price": "99.00",
                "attendee_name": "Test User",
            },
        ]
    return {
        "code": code,
        "email": "buyer@example.com",
        "total": total,
        "event": event,
        "positions": positions,
        "invoice_address": invoice_address,
    }


def _make_items_response(
    items: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    """Build a pretix items API response dict."""
    if items is None:
        items = [
            {
                "id": 100,
                "name": {"en": "Individual - In Person"},
                "variations": [],
            },
        ]
    return {"count": len(items), "results": items}


class TestBuildItemLookups:
    def test_builds_item_name_lookup(self) -> None:
        items = [{"id": 100, "name": {"en": "Individual - In Person"}, "variations": []}]
        item_names, _ = _build_item_lookups(items)
        assert item_names[100] == "Individual - In Person"

    def test_builds_variation_name_lookup(self) -> None:
        items = [
            {
                "id": 200,
                "name": {"en": "T-Shirt"},
                "variations": [
                    {"id": 10, "value": {"en": "Large"}},
                    {"id": 11, "value": {"en": "Medium"}},
                ],
            }
        ]
        _, variation_names = _build_item_lookups(items)
        assert variation_names[10] == "Large"
        assert variation_names[11] == "Medium"

    def test_handles_empty_items(self) -> None:
        item_names, variation_names = _build_item_lookups([])
        assert item_names == {}
        assert variation_names == {}


class TestParsePretixOrder:
    def test_extracts_order_fields(self) -> None:
        data = _make_order_response()
        item_names = {100: "Individual - In Person"}
        order = parse_pretix_order(data, item_names, {})

        assert isinstance(order, PretixOrder)
        assert order.code == "T0AF2"
        assert order.total == "$99.00"
        assert order.event_name == "pytexas-2025"
        assert order.line_items == ["1x Individual - In Person"]
        assert order.attendees == ["Test User"]

    def test_does_not_carry_the_buyer_email(self) -> None:
        data = _make_order_response()
        order = parse_pretix_order(data, {100: "Ticket"}, {})

        field_names = {field.name for field in dataclasses.fields(order)}
        assert "email" not in field_names
        assert "buyer@example.com" not in repr(order)

    def test_lists_distinct_attendee_names_in_order(self) -> None:
        positions: list[dict[str, object]] = [
            {"id": 1, "item": 100, "variation": None, "attendee_name": "Ada Lovelace"},
            {"id": 2, "item": 100, "variation": None, "attendee_name": None},
            {"id": 3, "item": 100, "variation": None, "attendee_name": "Grace Hopper"},
            {"id": 4, "item": 200, "variation": None, "attendee_name": "Ada Lovelace"},
            {"id": 5, "item": 200, "variation": None, "attendee_name": "  "},
            {"id": 6, "item": 200, "variation": None},
        ]
        data = _make_order_response(positions=positions)
        order = parse_pretix_order(data, {}, {})

        assert order.attendees == ["Ada Lovelace", "Grace Hopper"]

    def test_falls_back_to_invoice_name_without_attendee_names(self) -> None:
        positions: list[dict[str, object]] = [
            {"id": 1, "item": 100, "variation": None, "attendee_name": None},
        ]
        data = _make_order_response(
            positions=positions,
            invoice_address={"name": "Katherine Johnson", "company": ""},
        )
        order = parse_pretix_order(data, {}, {})

        assert order.attendees == ["Katherine Johnson"]

    def test_attendee_names_win_over_invoice_name(self) -> None:
        data = _make_order_response(invoice_address={"name": "Billing Contact"})
        order = parse_pretix_order(data, {}, {})

        assert order.attendees == ["Test User"]

    def test_no_names_anywhere_gives_no_attendees(self) -> None:
        positions: list[dict[str, object]] = [
            {"id": 1, "item": 100, "variation": None, "attendee_name": None},
        ]
        without_invoice = _make_order_response(positions=positions)
        blank_invoice = _make_order_response(positions=positions, invoice_address={"name": ""})

        assert parse_pretix_order(without_invoice, {}, {}).attendees == []
        assert parse_pretix_order(blank_invoice, {}, {}).attendees == []

    def test_lists_voucher_codes_used_on_positions(self) -> None:
        positions = [
            {"id": 1, "item": 100, "variation": None, "price": "0.00", "voucher": 7},
            {"id": 2, "item": 100, "variation": None, "price": "0.00", "voucher": 7},
            {"id": 3, "item": 100, "variation": None, "price": "99.00", "voucher": None},
            {"id": 4, "item": 100, "variation": None, "price": "0.00", "voucher": 9},
        ]
        data = _make_order_response(positions=positions)

        order = parse_pretix_order(
            data, {100: "Individual"}, {}, voucher_codes={7: "SPEAKER2027", 9: "SPONSOR2027"}
        )

        assert order.vouchers == ["SPEAKER2027", "SPONSOR2027"]

    def test_no_vouchers_gives_empty_list(self) -> None:
        order = parse_pretix_order(_make_order_response(), {100: "Individual"}, {})

        assert order.vouchers == []

    def test_unresolved_voucher_shows_its_id(self) -> None:
        positions = [{"id": 1, "item": 100, "variation": None, "price": "0.00", "voucher": 7}]
        data = _make_order_response(positions=positions)

        order = parse_pretix_order(data, {100: "Individual"}, {}, voucher_codes={})

        assert order.vouchers == ["#7"]

    def test_handles_multiple_line_items(self) -> None:
        positions: list[dict[str, object]] = [
            {"id": 1, "item": 100, "variation": None, "price": "99.00"},
            {"id": 2, "item": 100, "variation": None, "price": "99.00"},
            {"id": 3, "item": 200, "variation": 10, "price": "25.00"},
        ]
        data = _make_order_response(total="223.00", positions=positions)
        item_names = {100: "Individual - In Person", 200: "T-Shirt"}
        variation_names = {10: "Large"}
        order = parse_pretix_order(data, item_names, variation_names)

        assert "2x Individual - In Person" in order.line_items
        assert "1x T-Shirt - Large" in order.line_items

    def test_falls_back_to_unknown_item_when_id_not_in_lookup(self) -> None:
        data = _make_order_response()
        order = parse_pretix_order(data, {}, {})
        assert order.line_items == ["1x Unknown Item"]

    def test_formats_total_as_dollar_string(self) -> None:
        data = _make_order_response(total="99.00")
        order = parse_pretix_order(data, {100: "Ticket"}, {})
        assert order.total == "$99.00"

        data2 = _make_order_response(total="0.00")
        order2 = parse_pretix_order(data2, {100: "Ticket"}, {})
        assert order2.total == "$0.00"

    def test_raises_on_missing_code(self) -> None:
        data = _make_order_response()
        del data["code"]

        with pytest.raises(ValueError, match="code"):
            parse_pretix_order(data, {}, {})


class TestPretixOrderHistoryCompatibility:
    def test_decodes_a_result_recorded_before_attendees_existed(self) -> None:
        # Workflow histories recorded before this change hold an email key and no attendees
        old_result = {
            "code": "T0AF2",
            "email": "buyer@example.com",
            "total": "$99.00",
            "event_name": "PyTexas 2025",
            "line_items": ["1x Individual - In Person"],
        }
        converter = DataConverter.default.payload_converter

        payloads = converter.to_payloads([old_result])
        [order] = converter.from_payloads(payloads, [PretixOrder])

        assert order == PretixOrder(
            code="T0AF2",
            total="$99.00",
            event_name="PyTexas 2025",
            line_items=["1x Individual - In Person"],
        )
        assert order.attendees == []
        assert order.vouchers == []


class TestFetchPretixOrder:
    @respx.mock
    async def test_calls_correct_api_urls(self) -> None:
        env = {
            "PRETIX_API_TOKEN": "token-abc",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
            "PRETIX_BASE_URL": "https://pretix.eu/api/v1",
        }
        order_route = respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/orders/T0AF2/"
        ).mock(return_value=httpx.Response(200, json=_make_order_response()))
        items_route = respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/items/"
        ).mock(return_value=httpx.Response(200, json=_make_items_response()))

        with patch.dict(os.environ, env, clear=True):
            inp = FetchOrderInput(organizer="pytexas", event="2025", code="T0AF2")
            order = await fetch_pretix_order(inp)

        assert order_route.called
        assert items_route.called
        assert order.code == "T0AF2"

    @respx.mock
    async def test_passes_authorization_header(self) -> None:
        env = {
            "PRETIX_API_TOKEN": "token-secret",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
            "PRETIX_BASE_URL": "https://pretix.eu/api/v1",
        }
        order_route = respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/orders/T0AF2/"
        ).mock(return_value=httpx.Response(200, json=_make_order_response()))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/items/"
        ).mock(return_value=httpx.Response(200, json=_make_items_response()))

        with patch.dict(os.environ, env, clear=True):
            inp = FetchOrderInput(organizer="pytexas", event="2025", code="T0AF2")
            await fetch_pretix_order(inp)

        assert order_route.calls[0].request.headers["Authorization"] == "Token token-secret"

    @respx.mock
    async def test_raises_on_non_200_response(self) -> None:
        env = {
            "PRETIX_API_TOKEN": "token-abc",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
            "PRETIX_BASE_URL": "https://pretix.eu/api/v1",
        }
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/orders/NOPE/"
        ).mock(return_value=httpx.Response(404, json={"detail": "Not found."}))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/items/"
        ).mock(return_value=httpx.Response(200, json=_make_items_response()))

        with patch.dict(os.environ, env, clear=True):
            inp = FetchOrderInput(organizer="pytexas", event="2025", code="NOPE")
            with pytest.raises(httpx.HTTPStatusError):
                await fetch_pretix_order(inp)

    @respx.mock
    async def test_resolves_item_names_from_items_endpoint(self) -> None:
        env = {
            "PRETIX_API_TOKEN": "token-abc",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
            "PRETIX_BASE_URL": "https://pretix.eu/api/v1",
        }
        positions = [{"id": 1, "item": 100, "variation": None, "price": "99.00"}]
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/orders/T0AF2/"
        ).mock(return_value=httpx.Response(200, json=_make_order_response(positions=positions)))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/items/"
        ).mock(return_value=httpx.Response(200, json=_make_items_response()))

        with patch.dict(os.environ, env, clear=True):
            inp = FetchOrderInput(organizer="pytexas", event="2025", code="T0AF2")
            order = await fetch_pretix_order(inp)

        assert order.line_items == ["1x Individual - In Person"]

    @respx.mock
    async def test_resolves_voucher_codes_from_vouchers_endpoint(self) -> None:
        env = {
            "PRETIX_API_TOKEN": "token-abc",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
            "PRETIX_BASE_URL": "https://pretix.eu/api/v1",
        }
        positions = [{"id": 1, "item": 100, "variation": None, "price": "0.00", "voucher": 7}]
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/orders/T0AF2/"
        ).mock(return_value=httpx.Response(200, json=_make_order_response(positions=positions)))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/items/"
        ).mock(return_value=httpx.Response(200, json=_make_items_response()))
        voucher_route = respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/vouchers/7/"
        ).mock(return_value=httpx.Response(200, json={"id": 7, "code": "SPEAKER2027"}))

        with patch.dict(os.environ, env, clear=True):
            inp = FetchOrderInput(organizer="pytexas", event="2025", code="T0AF2")
            order = await fetch_pretix_order(inp)

        assert voucher_route.called
        assert voucher_route.calls[0].request.headers["Authorization"] == "Token token-abc"
        assert order.vouchers == ["SPEAKER2027"]

    @respx.mock
    async def test_shows_voucher_id_when_lookup_is_forbidden(self) -> None:
        env = {
            "PRETIX_API_TOKEN": "token-abc",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
            "PRETIX_BASE_URL": "https://pretix.eu/api/v1",
        }
        positions = [{"id": 1, "item": 100, "variation": None, "price": "0.00", "voucher": 7}]
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/orders/T0AF2/"
        ).mock(return_value=httpx.Response(200, json=_make_order_response(positions=positions)))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/items/"
        ).mock(return_value=httpx.Response(200, json=_make_items_response()))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/vouchers/7/"
        ).mock(return_value=httpx.Response(403, json={"detail": "You do not have permission."}))

        with patch.dict(os.environ, env, clear=True):
            inp = FetchOrderInput(organizer="pytexas", event="2025", code="T0AF2")
            order = await fetch_pretix_order(inp)

        assert order.vouchers == ["#7"]

    @respx.mock
    async def test_raises_when_voucher_lookup_fails_on_the_server(self) -> None:
        env = {
            "PRETIX_API_TOKEN": "token-abc",
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
            "PRETIX_BASE_URL": "https://pretix.eu/api/v1",
        }
        positions = [{"id": 1, "item": 100, "variation": None, "price": "0.00", "voucher": 7}]
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/orders/T0AF2/"
        ).mock(return_value=httpx.Response(200, json=_make_order_response(positions=positions)))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/items/"
        ).mock(return_value=httpx.Response(200, json=_make_items_response()))
        respx.get(
            "https://pretix.eu/api/v1/organizers/pytexas/events/2025/vouchers/7/"
        ).mock(return_value=httpx.Response(503))

        with patch.dict(os.environ, env, clear=True):
            inp = FetchOrderInput(organizer="pytexas", event="2025", code="T0AF2")
            with pytest.raises(httpx.HTTPStatusError):
                await fetch_pretix_order(inp)
