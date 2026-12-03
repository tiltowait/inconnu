"""roleplay/restore.py - Post Rolepost modals submitted after a restart.

A modal lives in memory, so a restart orphans one that's open. Its submission
carries the text, and its custom ID names the saved settings (new posts) or
the post (edits), so the modal can be rebuilt and submitted.

Submissions that can't be restored go unanswered. Discord then keeps the
modal open with its text and an error, so nothing typed is lost."""

from typing import TYPE_CHECKING, cast

import discord
from beanie import PydanticObjectId
from bson import ObjectId
from discord.types.components import Component as ComponentPayload
from loguru import logger

import errors
import services
from inconnu.roleplay.post import EDIT_POST_PREFIX, NEW_POST_PREFIX, PostModal
from models import RolepostState, RPPost, VChar

if TYPE_CHECKING:
    from bot import InconnuBot


async def handle_orphan(interaction: discord.Interaction) -> bool:
    """Handle a Rolepost modal submission no live modal took, returning
    whether it was one."""
    if not unclaimed(interaction):
        return False

    custom_id = interaction.custom_id or ""
    try:
        if (oid := _oid(custom_id, NEW_POST_PREFIX)) is not None:
            modal = await _rebuild_new(interaction, oid)
        elif (oid := _oid(custom_id, EDIT_POST_PREFIX)) is not None:
            modal = await _rebuild_edit(interaction, oid)
        else:
            return False
    except Exception:
        logger.exception("Couldn't restore a Rolepost modal")
        return True

    if modal is not None:
        await _submit(modal, interaction)
    return True


def unclaimed(interaction: discord.Interaction) -> bool:
    """Whether the interaction is a modal submission no live modal took.
    py-cord dispatches it in a task of its own, so the modal may not have set
    interaction.modal yet; until it does, it's in the store."""
    if interaction.type is not discord.InteractionType.modal_submit:
        return False
    if interaction.modal is not None or interaction.user is None:
        return False
    # No public API
    store = interaction.client._connection._modal_store._modals
    return (interaction.user.id, interaction.custom_id) not in store


def _oid(custom_id: str, prefix: str) -> PydanticObjectId | None:
    """The ID in a Rolepost modal's custom ID, if it has the prefix."""
    if not custom_id.startswith(prefix):
        return None
    oid = custom_id.removeprefix(prefix)
    return PydanticObjectId(oid) if ObjectId.is_valid(oid) else None


async def _rebuild_new(interaction: discord.Interaction, oid: PydanticObjectId) -> PostModal | None:
    """Rebuild a new post's modal from its saved settings, if they're still
    there and the user may still post as its character."""
    state = await RolepostState.get(oid)
    if state is None:
        logger.info("Rolepost state {} is gone", oid)
        return None

    character = await _character(interaction, state.header.charid)
    if character is None:
        logger.info("Rolepost state {}'s character is gone", oid)
        return None

    logger.info("Restored Rolepost modal {}", oid)
    return PostModal(character, _bot(interaction), title="Post", state=state)


async def _rebuild_edit(
    interaction: discord.Interaction, oid: PydanticObjectId
) -> PostModal | None:
    """Rebuild a post's edit modal, if the user can still edit it."""
    rp_post = await RPPost.get(oid)
    if rp_post is None or interaction.user is None or rp_post.user != interaction.user.id:
        logger.info("Rolepost {} can't be edited", oid)
        return None

    character = await _character(interaction, rp_post.header.charid)
    if character is None:
        logger.info("Rolepost {}'s character is gone", oid)
        return None

    channel = interaction.channel
    if not isinstance(channel, discord.abc.Messageable):
        return None
    try:
        # Its author is the webhook that can edit it
        message = await channel.fetch_message(rp_post.message_id)
    except discord.HTTPException:
        logger.info("Rolepost {}'s message is gone", oid)
        return None

    logger.info("Restored Rolepost edit modal {}", oid)
    return PostModal(character, _bot(interaction), title="Edit", rp_post=rp_post, message=message)


async def _character(interaction: discord.Interaction, charid: PydanticObjectId) -> VChar | None:
    """The character, if the user may still post as it, as when the modal
    opened: its owner, or a Storyteller (SPCs). The check needs a Member."""
    user = interaction.user
    if not isinstance(user, discord.Member) or interaction.guild_id is None:
        return None
    try:
        return await services.char_mgr.fetchone(interaction.guild_id, user, str(charid))
    except errors.CharacterError:
        return None


def _bot(interaction: discord.Interaction) -> InconnuBot:
    """The bot, for webhooks."""
    return cast("InconnuBot", interaction.client)


async def _submit(modal: PostModal, interaction: discord.Interaction):
    """Submit the modal, as py-cord's modal store would."""
    data = interaction.data or {}
    components = cast(list[ComponentPayload], data.get("components", []))
    try:
        modal._refresh(interaction, components)
        await modal.callback(interaction)
    except Exception as err:
        await modal.on_error(err, interaction)
