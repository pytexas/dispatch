# dispatch

PyTexas's communications dispatch service, powered by [Temporal](https://temporal.io).
It currently runs three workflows:

1. **Pretix orders**: listens for [pretix](https://pretix.eu) webhook notifications and posts formatted order summaries to a Discord channel.
2. **Monthly meetup dispatch**: announces a booked meetup across channels; creates the Discord scheduled event and posts the asset handoff to the marketing channel and a setup summary to the organizers channel.
   Started from the CLI by the meetup repo's `/meetup-update` automation.
3. **Weekly sales report**: every Monday at 9:00 AM Central, posts last week's pretix ticket sales to the order channel.

## Pretix Orders

When a new order is placed in pretix, this service:

1. Receives the webhook POST from pretix
2. Fetches the full order details from the pretix REST API
3. Formats a Discord embed with order code, total, buyer email, and purchased products
4. Sends the embed to a Discord channel via webhook

The pipeline is orchestrated by [Temporal](https://temporal.io), which provides automatic retries and durable execution. If Discord is temporarily unavailable, the notification is delivered when it recovers.

## Architecture

```mermaid
flowchart LR
    pretix -- "webhook POST" --> FastAPI
    FastAPI -- "starts workflow" --> Temporal
    Temporal --> fetch["Fetch order from pretix"]
    fetch --> format["Format embed"]
    format --> send["Send to Discord"]
```

**Services** (all run via Docker Compose):

| Service    | Description                                      |
|------------|--------------------------------------------------|
| `caddy`    | Reverse proxy, automatic HTTPS via Let's Encrypt |
| `temporal` | Temporal dev server with persistent SQLite       |
| `worker`   | Temporal worker executing activities             |
| `web`      | FastAPI app receiving pretix webhooks             |

**Source layout:**

```
src/pretix_discord/
├── api.py                 # FastAPI app (POST /webhook, GET /health)
├── config.py              # Settings loaded from environment variables
├── discord_activities.py  # Format embed, send Discord webhook
├── main.py                # FastAPI/uvicorn entrypoint
├── models.py              # All dataclasses (orders, embeds, inputs)
├── pretix_activities.py   # Fetch and parse pretix orders
├── worker.py              # Temporal worker entrypoint (registers both workflows)
└── workflow.py            # Workflow: fetch -> format -> send

src/meetup_dispatch/
├── activities.py          # Webhook posts, Discord event creation, message formatting
├── config.py              # Meetup settings loaded from environment variables
├── models.py              # Dispatch input, activity inputs, result
└── workflow.py            # Workflow: create event -> post marketing -> post organizers

src/sales_report/
├── activities.py          # Fetch pretix figures, week window, embed formatting
├── config.py              # Organizer/event settings, schedule, quota and item names
├── models.py              # Report inputs, quota counts, money totals
├── schedule.py            # Create or update the weekly Temporal schedule
└── workflow.py            # Workflow: fetch figures -> format -> send
```

## Monthly Meetup Dispatch

The meetup workflow is started manually (by the meetup repo's automation) once the month's assets exist:

```bash
temporal workflow start \
  --task-queue pretix-discord \
  --type MonthlyMeetupDispatch \
  --workflow-id "meetup-dispatch-2026-08" \
  --input '{"month": "August 2026",
            "date_display": "Tuesday, August 4 at 8:00 PM Central",
            "start_time_utc": "2026-08-05T01:00:00Z",
            "end_time_utc": "2026-08-05T02:00:00Z",
            "talk_title": "...", "speaker_name": "...", "promo_blurb": "...",
            "canva_link": "...", "card_png_link": "...", "run_of_show_link": "...",
            "attendance_form_link": "...", "questions_form_link": "...",
            "still_manual": "Canva page title rename, meetup.com event"}'
```

Inputs are links and strings only, never file bytes: Temporal caps a payload at 2MB, so the card image is passed as a Drive link.
The Discord event is created as an external event with the location text "PyTexas Stage" (stage-linked events have an audio quality bug).
If `PYTEXAS_DISCORD_BOT_TOKEN` is not configured, the event is skipped with a note and both webhook posts still go out with a TBD event link.

## Weekly Sales Report

Every Monday at 9:00 AM Central, a Temporal schedule starts `WeeklySalesReportWorkflow`.
It reads pretix (read-only) and posts one embed to the order channel (`DISCORD_WEBHOOK_URL`) as "PyTexas Sales Report", in gold so it stands apart from the green order posts.
The report covers the previous Monday 00:00 through Sunday 23:59:59, Central time.

It shows:

- Conference tickets X/Y (the "Tickets" quota) and days until the conference (from the pretix event's start date, Apr 16 for 2027).
- Early bird individual and corporate X/Y (the "Individual EB - CAP" and "Corporate EB - CAP" quotas).
- Regular individual and corporate tickets sold (no quota of their own; they share the Tickets pool).
- Every other conference ticket type sold, even at 0 (Student, Speaker, Sponsor, Organizer, and so on): whatever else is in the "Tickets" quota, so a type added in pretix shows up without a code change and the types always add up to the conference total.
- Tutorials, Network Event, and Appreciation X/Y (the "Tutorials", "Network Event", and "Thank You Event Tickets" quotas).
- Conference tickets sold last week.
- Money last week and so far: gross revenue first, then tickets, donations and merch, and fees (when there are any) in parentheses.

X is paid positions against the quota, $0 tickets included; pending orders do not count.
A ticket is any admission item (conference, tutorials, events); donations, pins, patches, and other non-admission items are donations and merch.
Money is gross revenue: everything in paid orders (every ticket, donation, and merch item plus order fees), with nothing taken out for refunds or payment processing, dated by when the payment was confirmed.
Canceled orders, tickets, and fees are not counted, which matches pretix's own revenue figure.
Quota and item names live in `src/sales_report/config.py`; if one is renamed in pretix, the report fails with an error naming it instead of posting wrong numbers.

The worker creates the schedule (ID `weekly-sales-report`) when it starts, or updates it if it already exists, so every deploy brings the schedule in line with the code and config.
An update keeps the schedule's paused state, so pausing it in the Temporal UI or CLI survives restarts:

```bash
temporal schedule toggle --schedule-id weekly-sales-report --pause --reason "event is over"
temporal schedule trigger --schedule-id weekly-sales-report   # post a report now
```

Next year's report is a config change: set `PRETIX_EVENT` and restart the worker.

## Prerequisites

- A server with [Docker](https://docs.docker.com/engine/install/) installed
- A domain name pointed at the server (for HTTPS)
- A pretix API token ([docs](https://docs.pretix.eu/api/tokenauth.html))
- A Discord webhook URL ([docs](https://support.discord.com/hc/en-us/articles/228383668-Intro-to-Webhooks))

## Configuration

Copy the example environment file and fill in your values:

```bash
cp .env.example .env
```

### Required variables

| Variable                     | Description                                      |
|------------------------------|--------------------------------------------------|
| `PRETIX_API_TOKEN`           | API token from your pretix organizer account     |
| `DISCORD_WEBHOOK_URL`        | Full Discord webhook URL for the pretix order channel |
| `DOMAIN`                     | Public domain for this service (used by Caddy for TLS) |
| `PYTEXAS_MARKETING_WEBHOOK`  | Webhook URL for the marketing channel (meetup dispatch) |
| `PYTEXAS_MEETUP_WEBHOOK`     | Webhook URL for the meetup organizers channel (meetup dispatch) |

### Optional meetup dispatch variables

| Variable                     | Default               | Description                          |
|------------------------------|-----------------------|--------------------------------------|
| `PYTEXAS_DISCORD_BOT_TOKEN`  | unset                 | Bot token with Manage Events; event creation is skipped without it |
| `PYTEXAS_GUILD_ID`           | `1012382914035597372` | PyTexas Discord guild ID             |

### Optional sales report variables

| Variable           | Default   | Description                               |
|--------------------|-----------|-------------------------------------------|
| `PRETIX_ORGANIZER` | `pytexas` | pretix organizer slug the report covers   |
| `PRETIX_EVENT`     | `2027`    | pretix event slug the report covers       |

The API token needs read access to orders, items, quotas, and the event.

### Optional variables

| Variable              | Default                    | Description                        |
|-----------------------|----------------------------|------------------------------------|
| `PRETIX_BASE_URL`     | `https://pretix.eu/api/v1` | pretix API base URL                |
| `TEMPORAL_ADDRESS`    | `temporal:7233`            | Temporal server address            |
| `TEMPORAL_NAMESPACE`  | `default`                  | Temporal namespace                 |
| `TEMPORAL_TASK_QUEUE` | `pretix-discord`           | Temporal task queue name           |

## Deployment

### 1. Provision a server

Any VPS with Docker works. On a fresh Ubuntu/Debian server:

```bash
curl -fsSL https://get.docker.com | sh
```

### 2. Clone and configure

```bash
git clone https://github.com/pytexas/dispatch.git
cd dispatch
cp .env.example .env
# Edit .env with your values
```

### 3. Point DNS

Create an A record for your domain pointing to the server's IP address. Caddy needs this to provision the TLS certificate.

### 4. Start the services

```bash
docker compose up -d
```

Caddy will automatically obtain a Let's Encrypt certificate on the first request. The services will restart automatically if the server reboots.

### 5. Configure pretix

In your pretix organizer settings:

1. Go to **Settings > Webhooks**
2. Add a new webhook with the URL: `https://YOUR_DOMAIN/webhook`
3. Select the **Order placed** event
4. Save

### 6. Verify

Check that the service is running:

```bash
curl https://YOUR_DOMAIN/health
# {"status":"ok"}
```

Check the Temporal UI at `http://YOUR_SERVER_IP:8233` to monitor workflows.

## Local Development

### Requirements

- Python 3.13+
- [uv](https://docs.astral.sh/uv/)
- [just](https://github.com/casey/just)

### Setup

```bash
uv sync
```

### Running checks

```bash
just check
```

This runs formatting (ruff), tests (pytest), linting (ruff), and type checking (mypy strict).

### Individual targets

```bash
just fmt        # Format code
just test       # Run tests
just lint       # Lint code
just typecheck  # Type check (mypy --strict)
```

## Smoke Test

With Docker Compose running locally:

```bash
curl -X POST http://localhost:8000/webhook \
  -H "Content-Type: application/json" \
  -d '{
    "notification_id": 99999,
    "organizer": "your-organizer",
    "event": "your-event",
    "code": "XXXXX",
    "action": "pretix.event.order.placed"
  }'
```

The workflow will appear in the Temporal UI. If the order code is valid and your tokens are configured, a Discord message will appear in the target channel.

## Monitoring

- **Health check:** `GET /health` returns `{"status": "ok"}`
- **Temporal UI:** Port 8233 — view workflow history, retries, and failures
- **Docker logs:** `docker compose logs -f worker` to watch activity execution

## License

MIT
