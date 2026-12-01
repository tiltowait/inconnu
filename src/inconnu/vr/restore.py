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

# Presses that arrive while their roll is being rebuilt use the same view
_rebuilding: dict[ObjectId, asyncio.Future[RollDisplay | None]] = {}
_tasks: set[asyncio.Task[None]] = set()


def handle_orphan(interaction: discord.Interaction) -> bool:
    """Take a press on a roll button that no live view took, returning whether
    it was one. The press runs in the background."""
    if interaction.type is not discord.InteractionType.component or interaction.view is not None:
        return False
    if _roll_id(interaction) is None:
        return False

    task = asyncio.create_task(restore_press(cast(AppInteraction, interaction)))
    _tasks.add(task)
    task.add_done_callback(_finish)
    return True


def _finish(task: asyncio.Task[None]):
    """Forget the task, logging any failure. Failures inside the press are
    reported by the view; these are failures to rebuild it."""
    _tasks.discard(task)
    if not task.cancelled() and (err := task.exception()) is not None:
        logger.opt(exception=err).error("Couldn't restore a roll")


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
    has its buttons disabled."""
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
        await _disable(interaction)
    else:
        await _press(view, interaction)


async def _rebuild(interaction: AppInteraction, oid: ObjectId) -> RollDisplay | None:
    """Rebuild the roll's view from its state. If it can't be rebuilt, disable
    the pressed buttons and return None."""
    state = await RollDisplayState.get(oid)
    if state is None or state.expired:
        await _disable(interaction)
        return None

    character = None
    if state.character is not None:
        character = await services.char_mgr.fetchid(state.character)
        if character is None:
            logger.info("Roll {}'s character was deleted", oid)
            await _disable(interaction)
            return None

    owner = await _user(interaction, state.owner)
    if owner is None:
        logger.info("Roll {}'s owner can't be found", oid)
        await _disable(interaction)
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
    custom_id = interaction.custom_id or ""
    button = view.button(custom_id)
    if button is None or button.disabled or view.is_finished():
        # The roll moved on, such as from a simultaneous press. Show where it is.
        await interaction.response.edit_message(view=view)
        return

    if (message := interaction.message) is not None:
        # The channel API can't edit an ephemeral message (a hidden roll's
        # buttons), so it keeps the interaction, as display() keeps the
        # followup. py-cord never replaces an interaction-backed handle.
        view.message = interaction if message.flags.ephemeral else message
    try:
        if await view.interaction_check(interaction):
            if view.state.hunt and view.listener is None:
                # Only now, since a view that never registers never times out
                # to remove the listener
                view.listener, view.timeout_handler = restore_hunt(
                    view.outcome, view.state.buttons.rerolled, view.hide_dice
                )
            await button.callback(interaction)
        else:
            await view.on_check_failure(interaction)
    except Exception as err:
        await view.on_error(err, button, interaction)


async def _disable(interaction: AppInteraction):
    """Disable the pressed message's buttons."""
    message = interaction.message
    if message is None:
        await interaction.response.defer()
        return

    view = discord.ui.View.from_message(message, timeout=None)
    for item in view.children:
        if isinstance(item, discord.ui.Button):
            item.disabled = True
    view.stop()  # Nothing to listen for
    await interaction.response.edit_message(view=view)
