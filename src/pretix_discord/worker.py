# ABOUTME: Temporal worker entrypoint.
# Registers workflows and activities, connects to Temporal, and runs the worker.

from __future__ import annotations

import asyncio
import logging

from temporalio.client import Client
from temporalio.worker import Worker

from meetup_dispatch.activities import (
    create_discord_event,
    post_marketing_webhook,
    post_organizers_webhook,
)
from meetup_dispatch.workflow import MonthlyMeetupDispatch
from pretix_discord.config import load_config
from pretix_discord.discord_activities import send_discord_webhook
from pretix_discord.pretix_activities import fetch_pretix_order
from pretix_discord.workflow import PretixWebhookWorkflow

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


async def main() -> None:
    """Connect to Temporal and run the worker until interrupted.

    Raises:
        ValueError: If required configuration is missing.
    """
    config = load_config()

    client = await Client.connect(
        config.temporal_address,
        namespace=config.temporal_namespace,
    )

    worker = Worker(
        client,
        task_queue=config.temporal_task_queue,
        workflows=[PretixWebhookWorkflow, MonthlyMeetupDispatch],
        activities=[
            fetch_pretix_order,
            send_discord_webhook,
            post_marketing_webhook,
            post_organizers_webhook,
            create_discord_event,
        ],
    )
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
