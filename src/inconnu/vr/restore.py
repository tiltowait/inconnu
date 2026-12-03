"""vr/restore.py - Rebuild a roll's buttons after a restart.

A RollDisplay lives in memory, so a restart orphans its buttons. Presses on
them reach on_interaction with no view (py-cord sets interaction.view when a
live one takes the press). This rebuilds the view from its saved state, runs
the press through it, and so registers it for later presses.

Not imported by inconnu.vr, since it imports macros, which import inconnu.vr."""

import asyncio
from typing import cast

import discord
from bson import ObjectId
from loguru import logger

import services
from ctx import AppInteraction
from inconnu.macros.roll import restore_hunt
from inconnu.vr.rolldisplay import CUSTOM_ID_PREFIX, RollDisplay
from models import RollDisplayState
from ui.expired import expire, unclaimed

# Presses that arrive while their roll is being rebuilt use the same view
_rebuilding: dict[ObjectId, asyncio.Future[RollDisplay | None]] = {}


async def handle_orphan(interaction: discord.Interaction) -> bool:
    """Handle a press on a roll button that no live view took, returning
    whether it was one. py-cord runs each on_interaction in its own task, so
    awaiting the press holds up nothing else."""
    if not unclaimed(interaction) or _roll_id(interaction) is None:
        return False

    try:
        await restore_press(cast(AppInteraction, interaction))
    except Exception:
        # Failures inside the press are reported by the view; these are
        # failures to rebuild it
        logger.exception("Couldn't restore a roll")
    return True


def _roll_id(interaction: discord.Interaction) -> ObjectId | None:
    """The roll ID in a roll button's custom ID, if it is one."""
    custom_id = interaction.custom_id or ""
    if not custom_id.startswith(CUSTOM_ID_PREFIX):
        return None
    oid = custom_id.removeprefix(CUSTOM_ID_PREFIX).split(":")[0]
    return ObjectId(oid) if ObjectId.is_valid(oid) else None


async def restore_press(interaction: AppInteraction):
    """Rebuild the pressed roll's view and press the button through it. A
    roll that can't be rebuilt (expired, or its character or owner is gone)
    is expired like any unclaimed component."""
    oid = _roll_id(interaction)
    if oid is None:
        raise ValueError(f"Not a roll button: {interaction.custom_id}")

    if (pending := _rebuilding.get(oid)) is not None:
        view = await pending
    else:
        future = asyncio.get_running_loop().create_future()
        _rebuilding[oid] = future
        try:
            view = await _rebuild(interaction, oid)
            future.set_result(view)
            if view is not None:
                # Held until the press's response registers the view
                await _press(view, interaction)
            return
        except Exception as err:
            if not future.done():
                # Waiting presses fail too, rather than disabling a roll that
                # may only have hit a passing error. The next press retries.
                future.set_exception(err)
                future.exception()  # Retrieved, in case no press is waiting
            raise
        finally:
            if not future.done():
                future.cancel()
            del _rebuilding[oid]

    if view is None:
        await expire(interaction)
    else:
        await _press(view, interaction)


async def _rebuild(interaction: AppInteraction, oid: ObjectId) -> RollDisplay | None:
    """Rebuild the roll's view from its state. If it can't be rebuilt, expire
    the press and return None."""
    state = await RollDisplayState.get(oid)
    if state is None or state.expired:
        await expire(interaction)
        return None

    character = None
    if state.character is not None:
        character = await services.char_mgr.fetchid(state.character)
        if character is None:
            logger.info("Roll {}'s character was deleted", oid)
            await expire(interaction)
            return None

    owner = await _user(interaction, state.owner)
    if owner is None:
        logger.info("Roll {}'s owner can't be found", oid)
        await expire(interaction)
        return None

    view = RollDisplay(state, guild=interaction.guild, owner=owner, character=character)
    view.restore_messages(interaction.client)
    logger.info("Restored roll {}", oid)
    return view


async def _user(interaction: AppInteraction, user_id: int) -> discord.Member | discord.User | None:
    """The user, as a member in guilds. Usually, they're the one pressing."""
    user = interaction.user
    if user is not None and user.id == user_id:
        return user

    if (guild := interaction.guild) is not None:
        if (member := guild.get_member(user_id)) is not None:
            return member
        try:
            return await guild.fetch_member(user_id)
        except discord.HTTPException:
            pass  # They left, but their roll may still be pressed by its roller

    return await interaction.client.get_or_fetch(discord.User, user_id, default=None)


async def _press(view: RollDisplay, interaction: AppInteraction):
    """Press the button through the view, as py-cord's dispatch would.
    Responding registers the view for later presses."""
    if (message := interaction.message) is not None:
        # The channel API can't edit an ephemeral message (a hidden roll's
        # buttons), so it keeps the interaction, as display() keeps the
        # followup. py-cord never replaces an interaction-backed handle.
        view.message = interaction if message.flags.ephemeral else message

    button = view.button(interaction.custom_id or "")
    restored_hunt = False
    try:
        # Checked first, since showing the saved state can turn buttons back
        # on if a save failed
        if not await view.interaction_check(interaction):
            await view.on_check_failure(interaction)
            return

        if view.state.hunt and view.listener is None:
            # Only now, since a view that never registers never times out to
            # remove the listener
            view.listener, view.timeout_handler = restore_hunt(
                view.outcome, view.state.buttons.rerolled, view.hide_dice
            )
            restored_hunt = True

        if button is None or button.disabled or view.is_finished():
            # The roll moved on, such as from a simultaneous press. Show where
            # it is.
            await interaction.response.edit_message(view=view)
        else:
            await button.callback(interaction)
    except Exception as err:
        if restored_hunt and not interaction.response.is_done():
            await _drop_hunt(view)
        if button is None:
            raise  # Logged by handle_orphan(); on_error needs the item
        await view.on_error(err, button, interaction)


async def _drop_hunt(view: RollDisplay):
    """Remove the hunt listener of a view that failed to respond, so never
    registered to time out and remove it. A simultaneous press on the same
    view restores it again."""
    if view.timeout_handler is not None:
        await view.timeout_handler(view.outcome)
    view.listener = view.timeout_handler = None
