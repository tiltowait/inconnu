"""ui/expired.py - Answer presses on components nothing is listening to."""

import discord
from discord.ui import BaseView, Button, DesignerView, View, ViewItem


def unclaimed(interaction: discord.Interaction) -> bool:
    """Whether the interaction is a component press no live view took.
    py-cord's view store sets interaction.view before on_interaction runs."""
    return interaction.type is discord.InteractionType.component and interaction.view is None


async def expire(interaction: discord.Interaction):
    """Tell the user the component has expired, and disable the message's
    components. Links keep working."""
    kind = "button" if _is_button(interaction) else "menu"
    notice = f"Sorry, that {kind} has expired."

    message = interaction.message
    if message is None or not message.components:
        await interaction.response.send_message(notice, ephemeral=True)
        return

    # Through the interaction, which can edit ephemeral messages
    await interaction.response.edit_message(view=disabled_view(message))
    await interaction.followup.send(notice, ephemeral=True)


def disabled_view(message: discord.Message) -> BaseView:
    """The message's components, disabled, except links. Components v2
    messages keep their content, which is made of components."""
    view: BaseView
    if message.flags.is_components_v2:
        view = DesignerView.from_message(message, timeout=None)
    else:
        view = View.from_message(message, timeout=None)

    links: list[ViewItem] = [
        item for item in view.walk_children() if isinstance(item, Button) and item.url
    ]
    view.disable_all_items(exclusions=links)
    view.stop()  # Nothing to listen for
    return view


def _is_button(interaction: discord.Interaction) -> bool:
    """Whether the pressed component is a button, rather than a select menu."""
    data = interaction.data or {}
    return data.get("component_type") == discord.ComponentType.button.value
