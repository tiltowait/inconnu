"""Tests for inconnu/roleplay/restore.py, which posts orphaned Rolepost modals."""

import random
from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import discord
import pytest
from beanie import PydanticObjectId
from discord.state import ConnectionState
from discord.ui.modal import ModalStore

import errors
import services
from bot import InconnuBot
from inconnu.roleplay import restore
from inconnu.roleplay.post import EDIT_POST_PREFIX, NEW_POST_PREFIX, PostModal
from models import HeaderSubdoc, RolepostState, RPPost, VChar
from tests.characters import gen_char
from tests.inconnu.roleplay.conftest import GUILD_ID, USER_ID, PostFactory

type MockFetchOne = AsyncMock
type MockInteraction = AsyncMock
type MockModalMethod = AsyncMock


def submission(
    custom_id: str, fields: dict[str, str] | None = None, user_id: int = USER_ID
) -> MockInteraction:
    """A modal submission, with each field's value by custom ID."""
    inter = AsyncMock(spec=discord.Interaction)
    inter.type = discord.InteractionType.modal_submit
    inter.custom_id = custom_id
    inter.modal = None
    inter.user = MagicMock(spec=discord.Member, id=user_id)
    inter.guild_id = GUILD_ID
    inter.response = AsyncMock(spec=discord.InteractionResponse)
    inter.channel = AsyncMock(spec=discord.TextChannel)
    inter.client = MagicMock(spec=InconnuBot)
    inter.client._connection = MagicMock(spec=ConnectionState)
    inter.client._connection._modal_store = ModalStore(inter.client._connection)
    rows = [
        {"type": 1, "components": [{"type": 4, "custom_id": field, "value": value}]}
        for field, value in (fields or {}).items()
    ]
    inter.data = {"custom_id": custom_id, "components": rows}
    return inter


def vampire() -> VChar:
    """A saved vampire."""
    vamp = gen_char("vampire")
    vamp.id = PydanticObjectId()
    return vamp


async def saved_state(character: VChar) -> RolepostState:
    """A new post's saved settings."""
    header = HeaderSubdoc.create(
        character,
        blush=None,
        location="Elysium",
        merits=None,
        flaws=None,
        temp=None,
        hunger=None,
    )
    state = RolepostState(id=PydanticObjectId(), header=header, mentions="<@10>")
    await state.insert()
    return state


@pytest.fixture
def fetchone() -> Generator[MockFetchOne]:
    """The character lookup, which checks the user may post as it."""
    with patch.object(services.char_mgr, "fetchone", new_callable=AsyncMock) as mock:
        yield mock


@pytest.fixture
def send_post() -> Generator[MockModalMethod]:
    """PostModal._send_rp_post(), which sends nothing."""
    with patch.object(PostModal, "_send_rp_post", autospec=True) as mock:
        yield mock


@pytest.fixture
def edit_post() -> Generator[MockModalMethod]:
    """PostModal._edit_rp_post(), which edits nothing."""
    with patch.object(PostModal, "_edit_rp_post", autospec=True) as mock:
        yield mock


# Unclaimed submissions


def test_unclaimed_submission():
    """A submission is unclaimed if no live modal took it."""
    assert restore.unclaimed(submission(f"{NEW_POST_PREFIX}1"))


def test_component_press_not_unclaimed_submission():
    """Component presses aren't modal submissions."""
    inter = submission(f"{NEW_POST_PREFIX}1")
    inter.type = discord.InteractionType.component

    assert not restore.unclaimed(inter)


def test_claimed_submission():
    """A live modal sets interaction.modal when it takes the submission."""
    inter = submission(f"{NEW_POST_PREFIX}1")
    inter.modal = MagicMock(spec=PostModal)

    assert not restore.unclaimed(inter)


def test_submission_awaiting_its_modal():
    """py-cord's dispatch may not have reached a live modal yet. It's still in
    the store."""
    inter = submission(f"{NEW_POST_PREFIX}1")
    store = inter.client._connection._modal_store
    store._modals[(USER_ID, f"{NEW_POST_PREFIX}1")] = MagicMock(spec=PostModal)

    assert not restore.unclaimed(inter)


# New posts


async def test_new_post_restored(fetchone: MockFetchOne, send_post: MockModalMethod):
    """A new post's submission posts its text with the saved settings, then
    forgets them. The character check gets the Member, so Storytellers can
    post as SPCs, as when the modal opened."""
    vamp = vampire()
    fetchone.return_value = vamp
    state = await saved_state(vamp)
    fields = {"message": "First", "message-1": "Second", "title": "A Title", "tags": "a; b"}
    inter = submission(f"{NEW_POST_PREFIX}{state.id}", fields)

    assert await restore.handle_orphan(inter)

    modal, _, contents = send_post.call_args.args
    assert contents == ["First\n\nSecond"]  # Short sections share a page
    assert modal._clean_title() == "A Title"
    assert modal._clean_tags() == ["a", "b"]
    assert modal.character is vamp
    assert modal.header.location == "Elysium"
    assert modal.mentions == "<@10>"
    inter.response.defer.assert_awaited_once()
    assert await RolepostState.get(state.id) is None
    assert fetchone.call_args.args == (GUILD_ID, inter.user, str(vamp.id))


@pytest.mark.parametrize(
    "error", [errors.CharacterNotFoundError, errors.WrongOwner, errors.WrongGuild]
)
async def test_new_post_character_gone(
    fetchone: MockFetchOne, send_post: MockModalMethod, error: type[errors.CharacterError]
):
    """A deleted or transferred character's post is left unanswered, so Discord
    keeps the modal open with its text."""
    fetchone.side_effect = error("Gone")
    state = await saved_state(vampire())
    inter = submission(f"{NEW_POST_PREFIX}{state.id}", {"message": "Text"})

    assert await restore.handle_orphan(inter)

    send_post.assert_not_awaited()
    inter.response.assert_not_called()


async def test_new_post_state_gone(send_post: MockModalMethod):
    """A post whose settings expired is left unanswered."""
    inter = submission(f"{NEW_POST_PREFIX}{PydanticObjectId()}", {"message": "Text"})

    assert await restore.handle_orphan(inter)

    send_post.assert_not_awaited()
    inter.response.assert_not_called()


async def test_rebuild_failure_logged(send_post: MockModalMethod):
    """A failure to rebuild is logged, and the submission left unanswered."""
    inter = submission(f"{NEW_POST_PREFIX}{PydanticObjectId()}", {"message": "Text"})

    with (
        patch.object(RolepostState, "get", AsyncMock(side_effect=RuntimeError("Down"))),
        patch.object(restore, "logger") as logger,
    ):
        assert await restore.handle_orphan(inter)

    logger.exception.assert_called_once()
    send_post.assert_not_awaited()


async def test_post_failure_reported(fetchone: MockFetchOne, send_post: MockModalMethod):
    """A failure while posting goes to the modal's error handler, as it would
    for a live modal."""
    vamp = vampire()
    fetchone.return_value = vamp
    state = await saved_state(vamp)
    inter = submission(f"{NEW_POST_PREFIX}{state.id}", {"message": "Text"})
    err = errors.WebhookError("No permission")
    send_post.side_effect = err

    with patch.object(PostModal, "on_error", autospec=True) as on_error:
        assert await restore.handle_orphan(inter)

    assert on_error.call_args.args[1:] == (err, inter)
    assert await RolepostState.get(state.id) is not None  # Restorable for a retry


# Edits


def http_error[E: discord.HTTPException](cls: type[E]) -> E:
    """A Discord failure of the given type."""
    return cls(MagicMock(spec=aiohttp.ClientResponse, status=404, reason="Error"), "Failed")


async def saved_post(make_post: PostFactory, **kwargs: Any) -> RPPost:
    """A saved Rolepost. Message IDs are unique across the test database."""
    post = make_post("Original", message_id=random.getrandbits(62), **kwargs)
    await post.insert()
    return post


async def test_edit_restored(
    make_post: PostFactory, fetchone: MockFetchOne, edit_post: MockModalMethod
):
    """An edit's submission edits the post's message with the new text. The
    character check gets the Member, so Storytellers can edit SPC posts."""
    vamp = vampire()
    fetchone.return_value = vamp
    post = await saved_post(make_post)
    fields = {"message": "Edited", "title": "A Title", "tags": ""}
    inter = submission(f"{EDIT_POST_PREFIX}{post.id}", fields)
    message = MagicMock(spec=discord.Message, id=post.message_id)
    inter.channel.fetch_message.return_value = message

    assert await restore.handle_orphan(inter)

    modal = edit_post.call_args.args[0]
    assert modal._clean_post_content() == "Edited"
    assert modal._clean_title() == "A Title"
    assert modal.post_to_edit.id == post.id
    assert modal.message is message
    assert modal.character is vamp
    assert fetchone.call_args.args == (GUILD_ID, inter.user, str(post.header.charid))
    inter.channel.fetch_message.assert_awaited_once_with(post.message_id)


async def test_edit_of_another_users_post(make_post: PostFactory, edit_post: MockModalMethod):
    """Only the post's author can edit it."""
    post = await saved_post(make_post, user=USER_ID + 1)
    inter = submission(f"{EDIT_POST_PREFIX}{post.id}", {"message": "Edited"})

    assert await restore.handle_orphan(inter)

    edit_post.assert_not_awaited()
    inter.response.assert_not_called()


async def test_edit_character_gone(
    make_post: PostFactory, fetchone: MockFetchOne, edit_post: MockModalMethod
):
    """A deleted or transferred character's post is left unanswered."""
    fetchone.side_effect = errors.CharacterNotFoundError("Gone")
    post = await saved_post(make_post)
    inter = submission(f"{EDIT_POST_PREFIX}{post.id}", {"message": "Edited"})

    assert await restore.handle_orphan(inter)

    edit_post.assert_not_awaited()
    inter.response.assert_not_called()


async def test_edit_message_gone(
    make_post: PostFactory, fetchone: MockFetchOne, edit_post: MockModalMethod
):
    """A post whose message can't be found is left unanswered."""
    fetchone.return_value = vampire()
    post = await saved_post(make_post)
    inter = submission(f"{EDIT_POST_PREFIX}{post.id}", {"message": "Edited"})
    inter.channel.fetch_message.side_effect = http_error(discord.NotFound)

    assert await restore.handle_orphan(inter)

    edit_post.assert_not_awaited()
    inter.response.assert_not_called()


# Other submissions


@pytest.mark.parametrize(
    "custom_id", ["other-modal", f"{NEW_POST_PREFIX}not-an-id", f"{EDIT_POST_PREFIX}"]
)
async def test_other_submissions_ignored(custom_id: str):
    """Other modals' submissions are left to the bot."""
    assert not await restore.handle_orphan(submission(custom_id))


async def test_claimed_submission_ignored():
    """A submission a live modal took is left to it."""
    inter = submission(f"{NEW_POST_PREFIX}{PydanticObjectId()}")
    inter.modal = MagicMock(spec=PostModal)

    assert not await restore.handle_orphan(inter)
