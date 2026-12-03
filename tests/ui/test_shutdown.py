"""Tests for ui/shutdown.py."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import aiohttp
import discord
import pytest
from discord.state import ConnectionState
from discord.ui import Button, View
from discord.ui.view import ViewStore

import services  # noqa: F401 - must load before ui (circular import via utils)
from inconnu.vr.rolldisplay import RollDisplay
from ui import shutdown

type MockClient = MagicMock
type MockView = MagicMock


def make_view(timeout: float | None = 180) -> View:
    """A view with a button."""
    view = View(timeout=timeout)
    view.add_item(Button(label="Press", custom_id=f"press-{id(view)}"))
    return view


def mock_view(view_type: type[View] = View, persistent=False) -> MockView:
    """A live view whose timeout handling is recorded."""
    view = MagicMock(spec=view_type)
    view.is_persistent.return_value = persistent
    return view


@pytest.fixture
def client() -> MockClient:
    """A client with a real view store."""
    client = MagicMock(spec=discord.Client)
    client._connection = MagicMock(spec=ConnectionState)
    client._connection._view_store = ViewStore(client._connection)
    return client


@pytest.fixture
def mock_live_views() -> Iterator[MagicMock]:
    """The live views, set by each test."""
    with patch.object(shutdown, "live_views") as mock:
        yield mock


async def test_live_views(client: MockClient):
    """Every unfinished view in the store, once each."""
    store: ViewStore = client._connection._view_store
    live, finished = make_view(), make_view()
    store.add_view(live, 1)
    store.add_view(finished, 2)
    finished.stop()

    assert shutdown.live_views(client) == [live]


async def test_end_views(client: MockClient, mock_live_views: MagicMock):
    """Views stop and clean up as on a timeout, except persistent views and
    rolls, which keep working after a restart."""
    ending = mock_view()
    persistent = mock_view(persistent=True)
    roll = mock_view(RollDisplay)
    mock_live_views.return_value = [ending, persistent, roll]

    await shutdown.end_views(client)

    ending.stop.assert_called_once()
    ending.on_timeout.assert_awaited_once()
    for view in (persistent, roll):
        view.stop.assert_not_called()
        view.on_timeout.assert_not_awaited()


async def test_end_view_stops_first(client: MockClient, mock_live_views: MagicMock):
    """A real view is finished by the time it cleans up."""
    view = make_view()
    finished = []

    async def on_timeout():
        """Note whether the view had stopped."""
        finished.append(view.is_finished())

    view.on_timeout = on_timeout
    mock_live_views.return_value = [view]

    await shutdown.end_views(client)

    assert finished == [True]


async def test_end_failures_ignored(client: MockClient, mock_live_views: MagicMock):
    """A view that fails to clean up doesn't keep the others from ending."""
    failed, other = mock_view(), mock_view()
    response = MagicMock(spec=aiohttp.ClientResponse, status=404)
    failed.on_timeout.side_effect = discord.NotFound(response, "Unknown Message")
    mock_live_views.return_value = [failed, other]

    await shutdown.end_views(client)

    other.on_timeout.assert_awaited_once()


async def test_end_times_out(client: MockClient, mock_live_views: MagicMock):
    """Shutdown doesn't wait on slow views for long."""
    view = mock_view()

    async def slow_timeout():
        """An edit stuck behind a rate limit."""
        await asyncio.sleep(10)

    view.on_timeout.side_effect = slow_timeout
    mock_live_views.return_value = [view]

    with (
        patch.object(shutdown, "SHUTDOWN_TIMEOUT", 0.01),
        patch.object(shutdown.logger, "warning") as mock_warning,
    ):
        await shutdown.end_views(client)

    mock_warning.assert_called_once_with("Ran out of time ending views")
