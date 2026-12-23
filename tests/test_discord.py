# ABOUTME: Tests for the Discord embed formatter activity.
# Validates that format_discord_embed() produces correct Discord webhook payloads.

from __future__ import annotations

from pretix_discord.discord_activities import format_discord_embed
from pretix_discord.models import (
    DiscordEmbed,
    DiscordFooter,
    DiscordPayload,
    PretixOrder,
)


def _make_order(
    *,
    code: str = "T0AF2",
    total: str = "$99.00",
    event_name: str = "PyTexas 2025",
    line_items: list[str] | None = None,
    attendees: list[str] | None = None,
    vouchers: list[str] | None = None,
) -> PretixOrder:
    return PretixOrder(
        code=code,
        total=total,
        event_name=event_name,
        line_items=line_items or ["1x Individual - In Person"],
        attendees=["Test User"] if attendees is None else attendees,
        vouchers=vouchers or [],
    )


class TestFormatDiscordEmbed:
    def test_embed_title(self) -> None:
        order = _make_order()
        payload = format_discord_embed(order)

        assert isinstance(payload, DiscordPayload)
        embed = payload.embeds[0]
        assert embed.title == "PyTexas 2025: A new order has been placed: T0AF2"

    def test_order_total_field(self) -> None:
        order = _make_order(total="$149.00")
        payload = format_discord_embed(order)

        embed = payload.embeds[0]
        total_fields = [f for f in embed.fields if f.name == "Order total"]
        assert len(total_fields) == 1
        assert total_fields[0].value == "$149.00"
        assert total_fields[0].inline is True

    def test_attendees_field_with_one_name(self) -> None:
        order = _make_order(attendees=["Ada Lovelace"])
        payload = format_discord_embed(order)

        embed = payload.embeds[0]
        attendee_fields = [f for f in embed.fields if f.name == "Attendees"]
        assert len(attendee_fields) == 1
        assert attendee_fields[0].value == "Ada Lovelace"
        assert attendee_fields[0].inline is True

    def test_attendees_field_lists_every_name(self) -> None:
        order = _make_order(attendees=["Ada Lovelace", "Grace Hopper"])
        payload = format_discord_embed(order)

        embed = payload.embeds[0]
        attendee_fields = [f for f in embed.fields if f.name == "Attendees"]
        assert attendee_fields[0].value == "Ada Lovelace\nGrace Hopper"

    def test_attendees_field_placeholder_without_names(self) -> None:
        order = _make_order(attendees=[])
        payload = format_discord_embed(order)

        embed = payload.embeds[0]
        attendee_fields = [f for f in embed.fields if f.name == "Attendees"]
        assert attendee_fields[0].value == "Not provided"

    def test_embed_has_no_email(self) -> None:
        order = _make_order()
        payload_dict = format_discord_embed(order).to_dict()

        field_names = [field["name"] for field in payload_dict["embeds"][0]["fields"]]
        assert "Email" not in field_names
        assert "@" not in repr(payload_dict)

    def test_voucher_field_lists_codes(self) -> None:
        order = _make_order(vouchers=["SPEAKER2027", "SPONSOR2027"])
        payload = format_discord_embed(order)

        embed = payload.embeds[0]
        voucher_fields = [f for f in embed.fields if f.name == "Voucher"]
        assert len(voucher_fields) == 1
        assert voucher_fields[0].value == "SPEAKER2027\nSPONSOR2027"
        assert voucher_fields[0].inline is True

    def test_no_voucher_field_without_vouchers(self) -> None:
        payload = format_discord_embed(_make_order(vouchers=[]))

        embed = payload.embeds[0]
        assert [f for f in embed.fields if f.name == "Voucher"] == []

    def test_purchased_products_field(self) -> None:
        order = _make_order(line_items=["2x Individual - In Person", "1x T-Shirt - Large"])
        payload = format_discord_embed(order)

        embed = payload.embeds[0]
        products_fields = [f for f in embed.fields if f.name == "Purchased products"]
        assert len(products_fields) == 1
        assert products_fields[0].value == "2x Individual - In Person\n1x T-Shirt - Large"
        assert products_fields[0].inline is False

    def test_username_and_footer(self) -> None:
        order = _make_order()
        payload = format_discord_embed(order)

        assert payload.username == "pretix"
        embed = payload.embeds[0]
        assert embed.footer.text == "pretix"

    def test_green_color_for_placed_action(self) -> None:
        order = _make_order()
        payload = format_discord_embed(order)

        assert payload.embeds[0].color == 3066993


class TestDiscordPayloadToDict:
    def test_sends_a_description_only_when_one_is_set(self) -> None:
        footer = DiscordFooter(text="pretix")
        payload = DiscordPayload(
            username="pretix",
            embeds=[
                DiscordEmbed(title="With", color=1, fields=[], footer=footer, description="Hi"),
                DiscordEmbed(title="Without", color=1, fields=[], footer=footer),
            ],
        )

        with_description, without_description = payload.to_dict()["embeds"]

        assert with_description["description"] == "Hi"
        assert "description" not in without_description
