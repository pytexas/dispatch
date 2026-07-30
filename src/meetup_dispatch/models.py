# ABOUTME: Data models for the meetup dispatch workflow.
# Contains all dataclasses used across activities and the workflow.

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MeetupDispatchInput:
    """Input for the MonthlyMeetupDispatch workflow.

    Links only, never file bytes: Temporal caps a payload at 2MB, so the card
    image is passed as a Drive link (claim check) rather than inline.
    """

    month: str
    date_display: str
    start_time_utc: str
    end_time_utc: str
    talk_title: str
    speaker_name: str
    promo_blurb: str
    canva_link: str
    card_png_link: str
    run_of_show_link: str
    attendance_form_link: str
    questions_form_link: str
    speaker_socials: str = ""
    meetup_com_link: str = "TBD"
    website_pr_link: str = "TBD"
    still_manual: str = ""
    rsvp_link: str = "https://pytexas.org/meetup/join"


@dataclass(frozen=True)
class PostWebhookInput:
    """Input for the webhook posting activities."""

    content: str
    channel: str


@dataclass(frozen=True)
class CreateEventInput:
    """Input for the create_discord_event activity."""

    name: str
    description: str
    start_time_utc: str
    end_time_utc: str


@dataclass(frozen=True)
class DispatchResult:
    """Result of a dispatch run.

    The Discord event link is "TBD" when event creation was skipped; notes
    explain anything that did not complete.
    """

    discord_event_link: str
    notes: list[str] = field(default_factory=list)
