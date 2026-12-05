"""Tests for ui/embeds.py."""

from unittest.mock import MagicMock

import discord
import pytest

from constants import MAX_EMBED_AUTHOR_LENGTH, MAX_EMBED_DESCRIPTION_LENGTH
from ui.embeds import ErrorEmbed

type MockMember = MagicMock


@pytest.fixture
def member() -> MockMember:
    """A member with a display name and avatar."""
    member = MagicMock(spec=discord.Member)
    member.display_name = "Member"
    member.guild_avatar = None
    member.display_avatar = MagicMock(spec=discord.Asset, url="https://example.com/a.png")
    return member


@pytest.mark.parametrize(
    "character,expected",
    [
        (None, "Member"),
        ("John Walker", "John Walker"),
        ("x" * MAX_EMBED_AUTHOR_LENGTH, "x" * MAX_EMBED_AUTHOR_LENGTH),
        ("x" * 2000, "x" * (MAX_EMBED_AUTHOR_LENGTH - 1) + "…"),
    ],
)
def test_error_embed_author(member: MockMember, character: str | None, expected: str):
    """The author is the character, if given, and never exceeds Discord's limit."""
    embed = ErrorEmbed(member, "Error", character=character)
    assert embed.author is not None
    assert embed.author.name == expected


@pytest.mark.parametrize(
    "err,expected",
    [
        ("Short", "Short"),
        ("x" * MAX_EMBED_DESCRIPTION_LENGTH, "x" * MAX_EMBED_DESCRIPTION_LENGTH),
        (SyntaxError("x" * 6000), "x" * (MAX_EMBED_DESCRIPTION_LENGTH - 1) + "…"),
    ],
)
def test_error_embed_description(member: MockMember, err: str | Exception, expected: str):
    """The description is the error, never exceeding Discord's limit."""
    embed = ErrorEmbed(member, err)
    assert embed.description == expected
