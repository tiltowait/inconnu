"""ui/shutdown.py - End live views when the bot shuts down.

Their components would stop working anyway, so each view ends as if it timed
out: its on_timeout() disables or removes them. Persistent views keep working
after a restart, and rolls are restored (see inconnu/vr/restore.py), so both
are left alone."""

import asyncio

import discord
from discord.ui import BaseView
from loguru import logger

from inconnu.vr.rolldisplay import RollDisplay

# Shutdown waits no longer than this for the views
SHUTDOWN_TIMEOUT = 5


async def end_views(client: discord.Client):
    """Time out every live view, as far as SHUTDOWN_TIMEOUT allows. Failures
    are logged and ignored: the message may be gone, or its interaction token
    expired."""
    views = [view for view in live_views(client) if _ends(view)]
    if not views:
        return

    logger.info("Ending {} view(s)", len(views))
    try:
        async with asyncio.timeout(SHUTDOWN_TIMEOUT):
            results = await asyncio.gather(*(_end(view) for view in views), return_exceptions=True)
    except TimeoutError:
        logger.warning("Ran out of time ending views")
        return

    for view, result in zip(views, results, strict=True):
        if isinstance(result, Exception):
            logger.debug("Couldn't end {}: {}", type(view).__name__, result)


def live_views(client: discord.Client) -> list[BaseView]:
    """The views listening for presses. py-cord has no public way to list
    them, so this reads its view store."""
    store = client._connection._view_store
    views = {view.id: view for view, _ in store._views.values()}
    return [view for view in views.values() if not view.is_finished()]


def _ends(view: BaseView) -> bool:
    """Whether the view should end at shutdown."""
    return not view.is_persistent() and not isinstance(view, RollDisplay)


async def _end(view: BaseView):
    """Stop the view and let it clean up as on a timeout."""
    view.stop()
    await view.on_timeout()
