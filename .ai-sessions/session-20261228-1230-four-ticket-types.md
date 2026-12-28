# Session Summary: Four Ticket Types in the Sales Report

**Date**: 2026-12-28
**Model**: claude-opus-5-6

## Key Actions

- Mason found the full list of ticket types too long for the report and asked for four lines: Individual, Corporate, Student, and Under 18.
- Replaced the "Regular" and "Other tickets" fields with one "Tickets sold" field. Early bird tickets count in it; the early bird X/Y caps stay in their own field.
- Individual is every Tickets quota item that is not Corporate, Student, or Under 18, so the four lines always add up to the conference total.
- Added the footer line "Individual includes Friends of PyTexas, Speakers, Sponsors, and Organizer tickets".

## Observations

- Texas Meetup Organizer tickets also count as Individual.
- A live read-only render (nothing posted) showed 11 + 0 + 1 + 0 = 12.
