"""Tests for ui/expired.py."""

from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.components import _component_factory
from discord.types.components import Component as ComponentPayload
from discord.ui import BaseView, Button, Container, DesignerView, Select, TextDisplay, View

import services  # noqa: F401 - must load before ui (circular import via utils)
from ui.expired import disabled_view, expire, unclaimed

LINK = "https://example.com"

type MockInteraction = AsyncMock
type MockMessage = MagicMock


def make_message(view: BaseView | None) -> MockMessage:
    """A message showing the view's components, as Discord sends them back."""
    message = MagicMock(spec=discord.Message)
    message.flags = discord.MessageFlags(is_components_v2=isinstance(view, DesignerView))
    payloads = view.to_components() if view is not None else []
    message.components = [_component_factory(cast(ComponentPayload, p)) for p in payloads]
    return message


def classic_view() -> View:
    """A view with a button, a select menu, and a link."""
    view = View(timeout=None)
    view.add_item(Button(label="Press", custom_id="press"))
    view.add_item(Button(label="Docs", url=LINK))
    view.add_item(Select(custom_id="pick", options=[discord.SelectOption(label="One")], row=1))
    return view


def v2_view() -> DesignerView:
    """A components v2 view, whose text is itself a component."""
    view = DesignerView(timeout=None)
    view.add_item(Container(TextDisplay("Page 1")))
    row = discord.ui.ActionRow(
        Button(label="Next", custom_id="next"), Button(label="Docs", url=LINK)
    )
    view.add_item(row)
    return view


def make_interaction(
    message: MockMessage | None, component_type=discord.ComponentType.button
) -> MockInteraction:
    """A press on the message's component."""
    inter = AsyncMock(spec=discord.Interaction)
    inter.type = discord.InteractionType.component
    inter.data = {"custom_id": "press", "component_type": component_type.value}
    inter.message = message
    inter.response = AsyncMock(spec=discord.InteractionResponse)
    inter.followup = AsyncMock(spec=discord.Webhook)
    return inter


def disabled_states(view: BaseView) -> dict[str, bool]:
    """Each interactive item's disabled state, by label or custom ID."""
    states = {}
    for item in view.walk_children():
        if isinstance(item, Button):
            states[str(item.label)] = item.disabled
        elif isinstance(item, Select):
            states[str(item.custom_id)] = item.disabled
    return states


@pytest.mark.parametrize(
    "interaction_type,live,expected",
    [
        (discord.InteractionType.component, False, True),
        (discord.InteractionType.component, True, False),
        (discord.InteractionType.application_command, False, False),
    ],
)
def test_unclaimed(interaction_type: discord.InteractionType, live: bool, expected: bool):
    """Only component presses that no live view took are unclaimed."""
    inter = MagicMock(spec=discord.Interaction)
    inter.type = interaction_type
    inter.view = MagicMock(spec=View) if live else None

    assert unclaimed(inter) is expected


async def test_disabled_view_classic():
    """Buttons and menus are disabled, but links keep working."""
    view = disabled_view(make_message(classic_view()))

    assert isinstance(view, View) and not isinstance(view, DesignerView)
    assert disabled_states(view) == {"Press": True, "Docs": False, "pick": True}
    assert view.is_finished()


async def test_disabled_view_v2():
    """A components v2 message keeps its content, with its buttons disabled."""
    view = disabled_view(make_message(v2_view()))

    assert isinstance(view, DesignerView)
    assert view.copy_text() == "Page 1"
    assert disabled_states(view) == {"Next": True, "Docs": False}


@pytest.mark.parametrize(
    "component_type,kind",
    [(discord.ComponentType.button, "button"), (discord.ComponentType.string_select, "menu")],
)
async def test_expire(component_type: discord.ComponentType, kind: str):
    """The message's components are disabled, and the user is told privately."""
    inter = make_interaction(make_message(classic_view()), component_type)

    await expire(inter)

    inter.response.edit_message.assert_awaited_once()
    view = inter.response.edit_message.await_args.kwargs["view"]
    assert disabled_states(view) == {"Press": True, "Docs": False, "pick": True}
    inter.followup.send.assert_awaited_once_with(f"Sorry, that {kind} has expired.", ephemeral=True)


@pytest.mark.parametrize("has_message", [True, False])
async def test_expire_without_components(has_message: bool):
    """Without components to disable, the user is still told."""
    inter = make_interaction(make_message(None) if has_message else None)

    await expire(inter)

    inter.response.edit_message.assert_not_awaited()
    inter.response.send_message.assert_awaited_once_with(
        "Sorry, that button has expired.", ephemeral=True
    )
