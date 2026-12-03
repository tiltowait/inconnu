"""Tests for inconnu/vr/rolldisplay.py embed, button generation, and button presses."""

import asyncio
import importlib
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, cast
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import aiohttp
import discord
import pytest
from beanie import PydanticObjectId
from bson import ObjectId
from discord.components import _component_factory
from discord.types.components import Component as ComponentPayload
from discord.ui import Button
from pymongo.errors import PyMongoError

import inconnu
import inconnu.vr.rolldisplay
import services
from constants import Theme
from ctx import AppCtx
from inconnu.character.impairment import impairment_reminder
from inconnu.vr import restore
from inconnu.vr.rolldisplay import RerollListener, RollDisplay, TimeoutHandler
from models import Impairment, ImpairmentCategory, RollDisplayState, VChar
from models.rolldisplaystate import ROLL_DISPLAY_TIMEOUT
from services.emoji import _EmojiManager
from tests.characters import gen_char

AVATAR = "https://example.com/avatar.png"
GUILD_ICON = "https://example.com/guild.png"
MESSAGE_ID = 4
JUMP_URL = "https://discord.com/channels/2/3/4"

# inconnu.macros exports a roll() function, which shadows the module
MACRO_ROLL = importlib.import_module("inconnu.macros.roll")
HUNT_LISTENERS: dict = getattr(MACRO_ROLL, "__HUNT_LISTENERS")

type PressHelper = Callable[["Screen"], Awaitable[None]]


@pytest.fixture
def owner() -> discord.Member:
    """The player who made the roll."""
    member = MagicMock(spec=discord.Member)
    member.id = 1
    member.display_name = "tiltowait"
    member.guild_avatar = AVATAR
    return member


@pytest.fixture
def intruder() -> discord.Member:
    """A player who didn't make the roll."""
    member = MagicMock(spec=discord.Member)
    member.id = 5
    return member


@pytest.fixture
def ctx(owner: discord.Member) -> AppCtx:
    """A mock AppCtx in a guild with an icon, invoked by the roll's owner."""
    ctx = MagicMock(spec=AppCtx)
    ctx.user = owner
    ctx.guild = MagicMock(spec=discord.Guild)
    ctx.guild.id = 2
    ctx.guild.icon = GUILD_ICON
    ctx.channel = MagicMock(spec=discord.TextChannel)
    ctx.channel.id = 3
    ctx.respond = AsyncMock()  # A property on ApplicationContext, so the spec can't infer it
    return ctx


@pytest.fixture(autouse=True)
def mock_can_emoji() -> Iterator[AsyncMock]:
    """Allow emoji by default."""
    with patch("services.settings.can_emoji", new_callable=AsyncMock, return_value=True) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_theme() -> Iterator[AsyncMock]:
    """Use the standard theme by default."""
    with patch(
        "services.settings.theme", new_callable=AsyncMock, return_value=Theme.STANDARD
    ) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_emojis() -> Iterator[None]:
    """Replace dice emoji with readable placeholders: ":ln_succ:", or
    ":bruised_ln_succ:" in a theme."""
    names = {
        f"{kind}_{face}" for kind in ("ln", "h") for face in ("bestial", "crit", "succ", "fail")
    }

    def placeholder(theme: Theme, name: str) -> str:
        """The emoji's placeholder, refusing unknown names as the manager does."""
        if name not in names:
            raise KeyError(name)
        return f":{theme}_{name}:" if theme else f":{name}:"

    emojis = MagicMock(spec=_EmojiManager)
    emojis.emoji = MagicMock(side_effect=placeholder)
    with patch("services.emojis", emojis):
        yield


@pytest.fixture(autouse=True)
def mock_log_roll() -> Iterator[AsyncMock]:
    """Prevent roll logging."""
    with patch("inconnu.stats.log_roll", new_callable=AsyncMock) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_get_message() -> Iterator[AsyncMock]:
    """Give the first response a message ID and a channel."""
    message = MagicMock(spec=discord.Message)
    message.id = MESSAGE_ID
    message.jump_url = JUMP_URL
    message.channel = MagicMock(spec=discord.TextChannel)
    message.channel.id = 3
    with patch("inconnu.vr.rolldisplay.get_message", new_callable=AsyncMock) as mock:
        mock.return_value = message
        yield mock


@pytest.fixture(autouse=True)
def mock_post_update() -> Iterator[AsyncMock]:
    """Stand in for the update channel. By default, the guild doesn't have
    one; show() can give it one."""
    with patch("services.post_update", new_callable=AsyncMock, return_value=None) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_rouse() -> Iterator[AsyncMock]:
    """Prevent surge Rouse checks."""
    with patch("inconnu.misc.perform_rouse", new_callable=AsyncMock) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_char_display() -> Iterator[AsyncMock]:
    """Prevent the Willpower Spent display."""
    with patch("inconnu.character.display", new_callable=AsyncMock) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_char_save() -> Iterator[AsyncMock]:
    """Prevent character saves."""
    with patch("models.vchar.VChar.save_changes", new_callable=AsyncMock) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_auto_impairment() -> Iterator[AsyncMock]:
    """The user's auto-impairment setting. Off by default, so reminders use the
    manual wording."""
    with patch("services.settings.auto_impairment", new_callable=AsyncMock) as mock:
        mock.return_value = False
        yield mock


def make_char(splat: str, hunger=1) -> VChar:
    """Generate a PC with an ID and the given Hunger."""
    char = gen_char(splat)
    char.id = PydanticObjectId()
    char.user = 1  # gen_char's user matches SPC_OWNER
    char.name = "Nadea Theron"
    char.hunger = hunger
    return char


def make_roll(
    normal: list[int],
    hunger: list[int],
    difficulty=0,
    pool_str: str | None = None,
    hunger_rating: int | None = None,
    impairment_penalty=Impairment.NONE,
) -> inconnu.Roll:
    """Generate a roll with predetermined dice."""
    if hunger_rating is None:
        hunger_rating = len(hunger)
    roll = inconnu.Roll(
        len(normal) + len(hunger),
        hunger_rating,
        difficulty,
        pool_str=pool_str,
        impairment_penalty=impairment_penalty,
    )
    roll.normal.dice = normal
    roll.hunger.dice = hunger
    return roll


def make_display(
    ctx: AppCtx,
    owner: discord.Member,
    roll: inconnu.Roll,
    comment: str | None = None,
    character: VChar | None = None,
    listener: RerollListener | None = None,
    timeout: TimeoutHandler | None = None,
    impairment_category: ImpairmentCategory | None = None,
    hide_dice=False,
    hunt=False,
) -> RollDisplay:
    """Create a RollDisplay, optionally with a listener and timeout handler."""
    return RollDisplay.new(
        ctx,
        roll,
        comment,
        character,
        owner,
        listener,
        timeout,
        impairment_category=impairment_category,
        hide_dice=hide_dice,
        hunt=hunt,
    )


def field_map(embed: discord.Embed) -> dict[str, str]:
    """Map the embed's field names to values."""
    return {field.name: field.value for field in embed.fields}


def button_summary(buttons: list | None) -> list[tuple] | None:
    """Reduce buttons to (label, style, disabled, row)."""
    if buttons is None:
        return None
    return [(b.label, b.style, b.disabled, b.row) for b in buttons]


# Title, color, thumbnail


@pytest.mark.parametrize(
    "normal,hunger,difficulty,title,color,thumbnail",
    [
        ([6, 6, 2], [], 2, "SUCCESS! (2)", 0x7777FF, "success"),
        ([6, 2], [], 2, "FAILURE! (1)", 0x808080, "fail"),
        ([2, 3], [], 1, "TOTAL FAILURE!", 0x000000, "total-fail"),
        ([6], [1], 2, "BESTIAL FAILURE!", 0x5C0700, "bestial"),
        ([10, 10], [], 3, "CRITICAL! (4)", 0x00FF00, "crit"),
        ([10], [10], 1, "MESSY CRITICAL! (4)", 0xEA3323, "messy"),
    ],
)
async def test_embed_outcome_presentation(
    ctx: AppCtx,
    owner: discord.Member,
    normal: list[int],
    hunger: list[int],
    difficulty: int,
    title: str,
    color: int,
    thumbnail: str,
):
    """Each outcome has its own title, color, and thumbnail."""
    display = make_display(ctx, owner, make_roll(normal, hunger, difficulty))
    embed = await render(display)
    assert embed.thumbnail is not None

    assert embed.title == title
    assert embed.colour == discord.Colour(color)
    assert embed.thumbnail.url == f"https://assets.inconnu.app/dice/{thumbnail}.webp"


async def test_embed_after_reroll(ctx: AppCtx, owner: discord.Member):
    """Rerolls keep the title and author line, and the Updates field shows the
    strategy and the original outcome."""
    roll = make_roll([6, 2], [], 2)
    display = make_display(ctx, owner, roll)

    screen = await show(display)
    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)
    embed = screen.embed
    assert embed is not None and embed.author is not None

    assert embed.title == "SUCCESS! (2)"
    assert embed.author.name == "tiltowait • DC 2"
    assert field_map(embed)["Dice"] == "2"

    last = embed.fields[-1]
    assert last.name == "Updates"
    assert (
        last.value == "`Reroll:` Rerolling Failures from `Failure (1)`"
    )  # No WP line without a character
    assert not last.inline


async def test_no_updates_field(ctx: AppCtx, owner: discord.Member):
    """Without a surge or reroll, there's no Updates field."""
    display = make_display(ctx, owner, make_roll([6, 2], [], 2), character=make_char("vampire"))
    embed = await render(display)

    assert "Updates" not in field_map(embed)


async def test_updates_order(ctx: AppCtx, owner: discord.Member):
    """Updates list the Surge, the reroll, then Willpower."""
    roll = make_roll([6, 2], [], 2)
    display = make_display(ctx, owner, roll, "surge", make_char("vampire"))
    screen = await show(display)
    await reroll(screen)
    await press_rouse_reroll(screen)
    await press_mark_wp(screen)
    assert screen.embed is not None

    assert field_map(screen.embed)["Updates"] == (
        "`Surge:` Rouse Made w/ Re-roll\n`Reroll:` Rerolling Failures from `Failure (1)`\n`WP:` Marked"
    )


# Author line


async def test_author_without_character(ctx: AppCtx, owner: discord.Member):
    """Without a character, the author is the player, and DC 0 is omitted."""
    display = make_display(ctx, owner, make_roll([6], [], 0))
    embed = await render(display)
    assert embed.author is not None

    assert embed.author.name == "tiltowait"
    assert embed.author.icon_url == AVATAR


async def test_author_with_character(ctx: AppCtx, owner: discord.Member):
    """A PC's name is shown with the player's avatar."""
    display = make_display(ctx, owner, make_roll([6], [], 3), character=make_char("vampire"))
    embed = await render(display)
    assert embed.author is not None

    assert embed.author.name == "Nadea Theron • DC 3"
    assert embed.author.icon_url == AVATAR


async def test_author_with_spc(ctx: AppCtx, owner: discord.Member):
    """An SPC gets the SPC marker and the guild icon."""
    char = make_char("vampire")
    char.user = VChar.SPC_OWNER
    display = make_display(ctx, owner, make_roll([6], [], 0), character=char)
    embed = await render(display)
    assert embed.author is not None

    assert embed.author.name == "Nadea Theron (SPC)"
    assert embed.author.icon_url == GUILD_ICON


# Dice field


async def test_dice_field_emoji(ctx: AppCtx, owner: discord.Member):
    """Dice are shown as emoji in rolled order, normal then hunger."""
    display = make_display(ctx, owner, make_roll([2, 10, 6], [1, 7], 3))
    embed = await render(display)
    field = embed.fields[0]

    assert field.name == "Margin: 0"
    assert field.value == ":ln_fail: :ln_crit: :ln_succ: :h_bestial: :h_succ:"
    assert not field.inline


async def test_dice_field_emoji_max_pool(ctx: AppCtx, owner: discord.Member):
    """A pool of exactly 30 still uses emoji."""
    display = make_display(ctx, owner, make_roll([6] * 30, []))
    embed = await render(display)

    assert ":ln_succ:" in embed.fields[0].value


async def test_dice_field_uses_roller_theme(
    ctx: AppCtx, owner: discord.Member, mock_theme: AsyncMock
):
    """Dice are shown in the roller's theme."""
    mock_theme.return_value = Theme.BRUISED
    embed = await render(make_display(ctx, owner, make_roll([6], [1])))

    assert embed.fields[0].value == ":bruised_ln_succ: :bruised_h_bestial:"
    mock_theme.assert_awaited_once_with(ctx)


async def test_no_theme_lookup_without_emoji(
    ctx: AppCtx, owner: discord.Member, mock_can_emoji: AsyncMock, mock_theme: AsyncMock
):
    """Text dice don't need a theme, so it isn't looked up."""
    mock_can_emoji.return_value = False
    await render(make_display(ctx, owner, make_roll([6], [])))

    mock_theme.assert_not_awaited()


async def test_dice_field_text_when_emoji_disallowed(
    ctx: AppCtx, owner: discord.Member, mock_can_emoji: AsyncMock
):
    """Accessibility mode shows sorted dice as text."""
    mock_can_emoji.return_value = False
    display = make_display(ctx, owner, make_roll([2, 10, 6], [1, 7], 3))
    embed = await render(display)
    field = embed.fields[0]

    assert field.name == "Margin: 0"
    assert field.value == "**Normal Dice:** 10, 6, 2\n**Hunger Dice:** 7, 1"
    assert not field.inline


async def test_dice_field_text_when_pool_too_large(ctx: AppCtx, owner: discord.Member):
    """Pools over 30 dice fall back to text."""
    display = make_display(ctx, owner, make_roll([6] * 31, []))
    embed = await render(display)

    assert (
        embed.fields[0].value == "**Normal Dice:** " + ", ".join(["6"] * 31) + "\n**Hunger:** None"
    )


async def test_dice_field_text_hunger_only(
    ctx: AppCtx, owner: discord.Member, mock_can_emoji: AsyncMock
):
    """With no normal dice, only the Hunger line is shown."""
    mock_can_emoji.return_value = False
    display = make_display(ctx, owner, make_roll([], [3, 8]))
    embed = await render(display)

    assert embed.fields[0].value == "**Hunger Dice:** 8, 3"


# Stat fields


async def test_stat_fields(ctx: AppCtx, owner: discord.Member):
    """Dice, Hunger, and Difficulty are inline fields in order."""
    display = make_display(ctx, owner, make_roll([6, 6, 6], [2, 2], 4))
    embed = await render(display)

    stats = [(f.name, f.value, f.inline) for f in embed.fields[1:4]]
    assert stats == [("Dice", "5", True), ("Hunger", "2", True), ("Difficulty", "4", True)]
    assert len(embed.fields) == 4  # No pool, not rerolled


@pytest.mark.parametrize(
    "pool_str",
    [
        "Strength + Brawl",
        "Wits + Animal Ken (Big Cats, Dogs) - 1",
        "Wits + Where the Shroud Thins",
        "-Strength + Beast's Fang",
        # Names are shown as stored, even if they look like CamelCase
        "Intelligence + QoNos",
        "Contacts (McAllister)",
    ],
)
async def test_pool_field(ctx: AppCtx, owner: discord.Member, pool_str: str):
    """Pools are shown with their traits' names as stored."""
    display = make_display(ctx, owner, make_roll([6], [], pool_str=pool_str))
    embed = await render(display)
    field = embed.fields[4]

    assert field.name == "Pool"
    assert field.value == pool_str
    assert field.inline


async def test_pool_field_with_impairment_penalty_number_pool(ctx: AppCtx, owner: discord.Member):
    """A penalized number-only pool has no pool string, so the Pool field shows
    its pre-penalty size and the penalty."""
    roll = make_roll([6, 6, 6], [], impairment_penalty=Impairment.PHYSICAL)
    roll.base_pool = 5
    embed = await render(make_display(ctx, owner, roll, character=make_char("vampire")))

    assert field_map(embed)["Pool"] == "5 - 2 (physical impairment)"


@pytest.mark.parametrize(
    "penalty,expected",
    [
        (Impairment.PHYSICAL, "Strength + Brawl - 2 (physical impairment)"),
        (Impairment.MENTAL, "Strength + Brawl - 2 (mental impairment)"),
        (Impairment.TOTAL, "Strength + Brawl - 2 (total impairment)"),
    ],
)
async def test_pool_field_with_impairment_penalty(
    ctx: AppCtx, owner: discord.Member, penalty: Impairment, expected: str
):
    """An applied penalty is shown in the Pool field, in lowercase."""
    roll = make_roll([6], [], pool_str="Strength + Brawl", impairment_penalty=penalty)
    embed = await render(make_display(ctx, owner, roll, character=make_char("vampire")))

    assert field_map(embed)["Pool"] == expected


# Hunger field


@pytest.mark.parametrize(
    "splat,char_hunger,hunger_dice,expected",
    [
        (None, 0, [5, 5], "2"),
        (None, 0, [], "0"),
        ("vampire", 0, [], "*Sated*"),
        ("vampire", 2, [5, 5], "2 (Current)"),
        ("vampire", 3, [5], "1"),
        ("vampire", 2, [], "0"),
        ("thin-blood", 0, [], "*Sated*"),
        ("thin-blood", 1, [5], "1 (Current)"),
        ("mortal", 0, [], "*Mortal*"),
        ("ghoul", 0, [], "*Mortal*"),
    ],
)
async def test_hunger_field(
    ctx: AppCtx,
    owner: discord.Member,
    splat: str | None,
    char_hunger: int,
    hunger_dice: list[int],
    expected: str,
):
    """The Hunger field reflects the character's Hunger and splat."""
    char = make_char(splat, char_hunger) if splat is not None else None
    display = make_display(ctx, owner, make_roll([6], hunger_dice), character=char)
    embed = await render(display)

    assert field_map(embed)["Hunger"] == expected


async def test_hunger_field_sated_requires_no_hunger_dice(ctx: AppCtx, owner: discord.Member):
    """A Hunger 0 vampire who rolls Hunger dice anyway sees the rating."""
    display = make_display(
        ctx, owner, make_roll([6], [5], hunger_rating=1), character=make_char("vampire", 0)
    )
    embed = await render(display)

    assert field_map(embed)["Hunger"] == "1"


# Footer


async def test_footer_absent(ctx: AppCtx, owner: discord.Member):
    """No comment and no impairment means no footer."""
    display = make_display(ctx, owner, make_roll([6], []), character=make_char("vampire"))
    embed = await render(display)

    assert embed.footer is None


async def test_footer_comment(ctx: AppCtx, owner: discord.Member):
    """The comment is the footer."""
    display = make_display(ctx, owner, make_roll([6], []), comment="Hello")
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == "Hello"


async def test_footer_impairment_only(ctx: AppCtx, owner: discord.Member):
    """Impairment is shown even without a comment."""
    char = make_char("vampire")
    char.willpower = "xxxxx"
    display = make_display(ctx, owner, make_roll([6], []), character=char)
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == impairment_reminder(char)


async def test_footer_comment_and_impairment(ctx: AppCtx, owner: discord.Member):
    """Impairment is appended to the comment on a new line."""
    char = make_char("vampire")
    char.willpower = "xxxxx"
    display = make_display(ctx, owner, make_roll([6], []), comment="Hello", character=char)
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == f"Hello\n{impairment_reminder(char)}"


# Impairment notes

PHYSICALLY_IMPAIRED = "//////"


async def test_footer_penalty_applied(ctx: AppCtx, owner: discord.Member):
    """An applied penalty replaces the reminder; the Pool field shows it instead."""
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll([6], [], pool_str="Strength + Brawl", impairment_penalty=Impairment.PHYSICAL)
    embed = await render(make_display(ctx, owner, roll, comment="Hello", character=char))
    assert embed.footer is not None

    assert embed.footer.text == "Hello"


@pytest.mark.parametrize("comment,expected", [(None, ""), ("Hello", "Hello\n")])
async def test_footer_penalty_ignored(
    ctx: AppCtx, owner: discord.Member, comment: str | None, expected: str
):
    """Ignoring a penalty that would apply shows an override notice."""
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll([6], [], pool_str="Strength + Brawl")
    display = make_display(
        ctx, owner, roll, comment, char, impairment_category=ImpairmentCategory.IGNORE
    )
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == expected + "Override: Impairment ignored"


async def test_footer_reminder_with_auto_impairment(
    ctx: AppCtx, owner: discord.Member, mock_auto_impairment: AsyncMock
):
    """Users with auto-impairment on aren't told to subtract dice themselves, even
    on rolls the Impairment doesn't penalize."""
    mock_auto_impairment.return_value = True
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll([6], [], pool_str="Wits + Awareness")
    embed = await render(make_display(ctx, owner, roll, character=char))
    assert embed.footer is not None

    assert embed.footer.text == (
        "You are physically impaired. Your physical rolls will receive a -2 penalty."
    )
    mock_auto_impairment.assert_awaited_once_with(ctx)


async def test_auto_impairment_not_looked_up_without_character(
    ctx: AppCtx, owner: discord.Member, mock_auto_impairment: AsyncMock
):
    """Character-less rolls have no reminder to word, so the setting isn't needed."""
    await render(make_display(ctx, owner, make_roll([6], [])))
    mock_auto_impairment.assert_not_awaited()


async def test_footer_ignored_penalty_that_would_not_apply(ctx: AppCtx, owner: discord.Member):
    """Ignoring has no effect on rolls the impairment doesn't penalize, so the
    reminder is shown instead of an override notice."""
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll([6], [], pool_str="Wits + Awareness")
    display = make_display(
        ctx, owner, roll, character=char, impairment_category=ImpairmentCategory.IGNORE
    )
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == impairment_reminder(char)


@pytest.mark.parametrize(
    "penalty,override",
    [
        (Impairment.PHYSICAL, None),
        (Impairment.NONE, ImpairmentCategory.IGNORE),
        (Impairment.NONE, ImpairmentCategory.MENTAL),
        (Impairment.NONE, None),
    ],
)
async def test_footer_incapacitation_takes_priority(
    ctx: AppCtx,
    owner: discord.Member,
    penalty: Impairment,
    override: ImpairmentCategory | None,
):
    """Torpor and death are always shown, whatever happened to the penalty."""
    char = make_char("vampire")
    char.health = "xxxxxx"
    roll = make_roll([6], [], pool_str="Strength + Brawl", impairment_penalty=penalty)
    display = make_display(ctx, owner, roll, "Hello", char, impairment_category=override)
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == "Hello\nYou are IN TORPOR!"


async def test_footer_category_override_adds_penalty(ctx: AppCtx, owner: discord.Member):
    """A category that makes the Impairment apply shows the penalty and why."""
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll(
        [6], [], pool_str="Charisma + Performance", impairment_penalty=Impairment.PHYSICAL
    )
    display = make_display(
        ctx, owner, roll, character=char, impairment_category=ImpairmentCategory.PHYSICAL
    )
    embed = await render(display)
    assert embed.footer is not None

    assert field_map(embed)["Pool"] == "Charisma + Performance - 2 (physical impairment)"
    assert embed.footer.text == "Override: Physical roll"


async def test_footer_category_override_removes_penalty(ctx: AppCtx, owner: discord.Member):
    """A category that stops the Impairment applying replaces the reminder."""
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll([6], [], pool_str="Strength + Brawl")
    display = make_display(
        ctx, owner, roll, character=char, impairment_category=ImpairmentCategory.MENTAL
    )
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == "Override: Mental/Social roll"


async def test_footer_category_override_without_effect(ctx: AppCtx, owner: discord.Member):
    """Choosing the category the bot would have detected anyway isn't mentioned."""
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll([6], [], pool_str="Strength + Brawl", impairment_penalty=Impairment.PHYSICAL)
    display = make_display(
        ctx,
        owner,
        roll,
        comment="Hello",
        character=char,
        impairment_category=ImpairmentCategory.PHYSICAL,
    )
    embed = await render(display)
    assert embed.footer is not None

    assert embed.footer.text == "Hello"


# Surging


@pytest.mark.parametrize(
    "pool_str,comment,expected",
    [
        (None, "surge", True),
        (None, "Surge", True),
        (None, "SURGE for the win", True),
        (None, "biting, surge", True),
        ("Strength + Brawl + surge", None, True),
        (None, "surge, then bite", True),
        ("Strength + Brawl + Surge", None, True),
        ("Surge + Strength - 1", None, True),
        (None, "surged earlier", False),
        (None, "resurge", False),
        (None, "insurgent", False),
        (None, "no blood", False),
        (None, None, False),
        # Multiword traits and specialties naming Surge aren't the Surge trait
        ("Strength + Surge Strike", None, False),
        ("Brawl (Power Surge) + Strength", None, False),
        ("Strength + Surge Strike", "surge", True),
    ],
)
async def test_surging(
    ctx: AppCtx, owner: discord.Member, pool_str: str | None, comment: str | None, expected: bool
):
    """Vampires surge when the pool has the Surge trait, or "surge" appears in
    the comment."""
    roll = make_roll([6], [], pool_str=pool_str)
    display = make_display(ctx, owner, roll, comment=comment, character=make_char("vampire"))

    assert display.surging is expected


@pytest.mark.parametrize("splat", ["thin-blood", "ghoul"])
async def test_surging_other_splats(ctx: AppCtx, owner: discord.Member, splat: str):
    """Thin-bloods and ghouls can surge."""
    char = make_char(splat)
    display = make_display(ctx, owner, make_roll([6], []), comment="surge", character=char)

    assert display.surging


async def test_surging_mortal(ctx: AppCtx, owner: discord.Member):
    """Mortals never surge."""
    char = make_char("mortal")
    display = make_display(ctx, owner, make_roll([6], []), comment="surge", character=char)

    assert not display.surging


async def test_surging_no_character(ctx: AppCtx, owner: discord.Member):
    """Rolls without a character never surge."""
    display = make_display(ctx, owner, make_roll([6], []), comment="surge")

    assert not display.surging


async def test_surging_from_impairment_comment(ctx: AppCtx, owner: discord.Member):
    """Surge detection checks the comment as displayed, including impairment."""
    char = make_char("vampire")
    char.willpower = "xxxxx"
    display = make_display(ctx, owner, make_roll([6], []), comment="surge", character=char)

    assert display.surging


# Hidden dice


async def test_hidden_embed(ctx: AppCtx, owner: discord.Member):
    """Hidden rolls replace the dice and size fields with Margin and Difficulty
    in the description, keeping the outcome and pool string."""
    roll = make_roll([10, 6, 2], [1], 2, pool_str="Strength + Brawl")
    char = make_char("vampire")
    shown = await render(make_display(ctx, owner, roll, "Hello", char))
    hidden = await render(make_display(ctx, owner, roll, "Hello", char, hide_dice=True))
    assert hidden.author is not None and shown.author is not None
    assert hidden.thumbnail is not None and shown.thumbnail is not None
    assert hidden.footer is not None and shown.footer is not None

    assert hidden.title == shown.title == "SUCCESS! (2)"
    assert hidden.colour == shown.colour
    assert hidden.author.name == shown.author.name == "Nadea Theron • DC 2"
    assert hidden.thumbnail.url == shown.thumbnail.url
    assert hidden.footer.text == shown.footer.text == "Hello"
    assert hidden.description == "**Margin:** 0\n**Difficulty:** 2"
    assert field_map(hidden) == {"Pool": "Strength + Brawl"}


@pytest.mark.parametrize("use_emoji", [True, False])
async def test_hidden_embed_has_no_dice(
    ctx: AppCtx, owner: discord.Member, mock_can_emoji: AsyncMock, use_emoji: bool
):
    """Neither emoji nor text dice are shown."""
    mock_can_emoji.return_value = use_emoji
    roll = make_roll([10, 6, 2], [1], 2, pool_str="Strength + Brawl")
    embed = await render(make_display(ctx, owner, roll, hide_dice=True))

    assert embed.description == "**Margin:** 0\n**Difficulty:** 2"
    assert field_map(embed) == {"Pool": "Strength + Brawl"}


@pytest.mark.parametrize(
    "pool_str,penalty,expected",
    [
        (None, Impairment.NONE, "`Hidden`"),
        (None, Impairment.PHYSICAL, "`Hidden`"),
        ("Strength + Brawl", Impairment.PHYSICAL, "Strength + Brawl"),
    ],
)
async def test_hidden_pool_field(
    ctx: AppCtx,
    owner: discord.Member,
    pool_str: str | None,
    penalty: Impairment,
    expected: str,
):
    """Number-only pools are hidden. Trait pools aren't, but their Impairment
    penalty is, since it reveals the character's condition."""
    roll = make_roll([6, 6, 6], [], pool_str=pool_str, impairment_penalty=penalty)
    roll.base_pool = 5
    embed = await render(make_display(ctx, owner, roll, hide_dice=True))

    assert field_map(embed) == {"Pool": expected}


@pytest.mark.parametrize(
    "health,pool_str,override",
    [
        (PHYSICALLY_IMPAIRED, "Wits + Awareness", None),  # Reminder
        (PHYSICALLY_IMPAIRED, "Strength + Brawl", ImpairmentCategory.IGNORE),  # Override
        ("xxxxxx", "Strength + Brawl", None),  # Torpor
    ],
)
async def test_hidden_footer_omits_impairment(
    ctx: AppCtx,
    owner: discord.Member,
    health: str,
    pool_str: str,
    override: ImpairmentCategory | None,
):
    """Impairment notes reveal the character's condition, so only the roller's
    private copy shows them. Everyone sees the comment."""
    char = make_char("vampire")
    char.health = health
    roll = make_roll([6], [], pool_str=pool_str)
    display = make_display(
        ctx, owner, roll, "Hello", char, impairment_category=override, hide_dice=True
    )
    screen = await show(display)
    assert screen.embed is not None and screen.embed.footer is not None
    assert screen.private is not None and screen.private.embed is not None
    assert screen.private.embed.footer is not None

    assert screen.embed.footer.text == "Hello"
    assert screen.private.embed.footer.text == display.comment
    assert screen.private.embed.footer.text != "Hello"


async def test_hidden_footer_without_comment(ctx: AppCtx, owner: discord.Member):
    """With no comment, the public message has no footer, even if impaired."""
    char = make_char("vampire")
    char.health = PHYSICALLY_IMPAIRED
    roll = make_roll([6], [], pool_str="Wits + Awareness")
    embed = await render(make_display(ctx, owner, roll, character=char, hide_dice=True))

    assert embed.footer is None or embed.footer.text is None


async def test_hidden_embed_after_reroll(ctx: AppCtx, owner: discord.Member):
    """Rerolls keep the dice hidden and still show the original outcome."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True))
    await reroll(screen)
    embed = screen.embed
    assert embed is not None

    assert embed.title == "SUCCESS! (2)"
    assert embed.description == "**Margin:** 0\n**Difficulty:** 2"
    assert field_map(embed) == {
        "Pool": "`Hidden`",
        "Updates": "`Reroll:` Rerolling Failures from `Failure (1)`",
    }


# Buttons (initial roll)

PRIMARY = discord.ButtonStyle.primary
SECONDARY = discord.ButtonStyle.secondary
DANGER = discord.ButtonStyle.danger


async def test_buttons_all_enabled(ctx: AppCtx, owner: discord.Member):
    """A messy crit with failures enables every strategy."""
    display = make_display(ctx, owner, make_roll([10, 2], [10], 1))

    assert (await show(display)).buttons == [
        ("Re-Roll Failures", PRIMARY, False, None),
        ("Max Crits", PRIMARY, False, None),
        ("Avoid Messy", PRIMARY, False, None),
        ("Risky Avoid", PRIMARY, False, None),
    ]


async def test_buttons_partially_disabled(ctx: AppCtx, owner: discord.Member):
    """Unavailable strategies are shown but disabled."""
    display = make_display(ctx, owner, make_roll([6, 6], []))

    assert (await show(display)).buttons == [
        ("Re-Roll Failures", PRIMARY, True, None),
        ("Max Crits", PRIMARY, False, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
    ]


async def test_buttons_max_crits_disabled(ctx: AppCtx, owner: discord.Member):
    """Max Crits is disabled when it can't help, even if failures can be rerolled."""
    display = make_display(ctx, owner, make_roll([2], [5]))

    assert (await show(display)).buttons == [
        ("Re-Roll Failures", PRIMARY, False, None),
        ("Max Crits", PRIMARY, True, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
    ]


async def test_buttons_all_disabled(ctx: AppCtx, owner: discord.Member):
    """With no useful strategy, all buttons are still shown, but disabled."""
    display = make_display(ctx, owner, make_roll([10], []))

    assert (await show(display)).buttons == [
        ("Re-Roll Failures", PRIMARY, True, None),
        ("Max Crits", PRIMARY, True, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
    ]


async def test_buttons_wp_unavailable(ctx: AppCtx, owner: discord.Member):
    """Pools without Attributes or Skills can't use Willpower."""
    display = make_display(ctx, owner, make_roll([6, 2], [], pool_str="Hunger + Potence"))

    assert (await show(display)).buttons == [
        ("WP Unavailable (p.158)", SECONDARY, True, None),
    ]


async def test_buttons_with_surge(ctx: AppCtx, owner: discord.Member):
    """Surging adds Rouse buttons on the second row."""
    display = make_display(
        ctx, owner, make_roll([6, 2], []), comment="surge", character=make_char("vampire")
    )

    assert (await show(display)).buttons == [
        ("Re-Roll Failures", PRIMARY, False, None),
        ("Max Crits", PRIMARY, False, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
        ("Rouse", DANGER, False, 1),
        ("Rouse w/ Reroll", DANGER, False, 1),
    ]


async def test_buttons_wp_unavailable_with_surge(ctx: AppCtx, owner: discord.Member):
    """Rouse buttons still appear when Willpower is unavailable."""
    roll = make_roll([6, 2], [], pool_str="Potence")
    display = make_display(ctx, owner, roll, comment="surge", character=make_char("vampire"))

    assert (await show(display)).buttons == [
        ("WP Unavailable (p.158)", SECONDARY, True, None),
        ("Rouse", DANGER, False, 1),
        ("Rouse w/ Reroll", DANGER, False, 1),
    ]


# Buttons (after reroll)


async def test_buttons_rerolled_no_character(ctx: AppCtx, owner: discord.Member):
    """Character-less rerolls have no buttons."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [])))
    await reroll(screen)

    assert screen.buttons is not None
    assert all(disabled for _, _, disabled, _ in screen.buttons)
    assert not screen.listening


async def test_buttons_rerolled_with_character(ctx: AppCtx, owner: discord.Member):
    """Characters can mark Willpower after a reroll."""
    display = make_display(ctx, owner, make_roll([6, 2], []), character=make_char("vampire"))
    screen = await show(display)
    await reroll(screen)

    assert screen.buttons == [("Mark WP Use", PRIMARY, False, None)]


async def test_buttons_rerolled_with_surge(ctx: AppCtx, owner: discord.Member):
    """Unused surges remain available after a reroll, on the first row."""
    display = make_display(
        ctx, owner, make_roll([6, 2], []), comment="surge", character=make_char("vampire")
    )
    screen = await show(display)
    await reroll(screen)

    assert screen.buttons == [
        ("Mark WP Use", PRIMARY, False, None),
        ("Rouse", DANGER, False, None),
        ("Rouse w/ Reroll", DANGER, False, None),
    ]


async def test_buttons_rerolled_after_surging(ctx: AppCtx, owner: discord.Member):
    """Rouse buttons disappear once the surge is used."""
    display = make_display(
        ctx, owner, make_roll([6, 2], []), comment="surge", character=make_char("vampire")
    )
    screen = await show(display)
    await press_rouse(screen)
    await reroll(screen)

    assert screen.buttons == [("Mark WP Use", PRIMARY, False, None)]


# Interaction harness
#
# These helpers are the only code that knows how RollDisplay talks to Discord.
# Tests show a roll, press buttons by label, and check what the message looks
# like afterward. If RollDisplay's internals change, update the helpers, not
# the tests.


@dataclass
class Message:
    """What Discord currently shows for one message."""

    handle: Any = None  # What RollDisplay was given to refer to the message
    title: str | None = None  # Update channel posts only
    content: str | None = None
    embed: discord.Embed | None = None
    buttons: list[tuple] | None = None
    view: discord.ui.View | None = None

    def record(self, **kwargs: Any):
        """Apply a message send or edit. Omitted keys keep their current values."""
        if "embed" in kwargs:
            self.embed = kwargs["embed"]
        if "view" in kwargs:
            self.view = kwargs["view"]
            self.buttons = button_summary(self.view.children) if self.view else None


@dataclass
class Screen:
    """What Discord currently shows for a roll. A hidden roll has two messages:
    the public one, and the roller's private copy, which has the buttons."""

    display: RollDisplay
    ctx: AppCtx
    public: Message = field(default_factory=Message)
    private: Message | None = None
    update_channel: list[Message] = field(default_factory=list)
    ephemeral: list[str] = field(default_factory=list)
    command: AsyncMock | None = None  # The roll command's interaction
    restarted: bool = False  # The bot restarted, so the next press restores the view

    def record_ephemeral(self, content: str, **_: Any):
        """Record an ephemeral reply to a button press."""
        self.ephemeral.append(content)

    @property
    def report(self) -> Message | None:
        """A hidden roll's full-roll report in the update channel."""
        return next((post for post in self.update_channel if post.title == "Hidden roll"), None)

    @property
    def controls(self) -> Message:
        """The message with the buttons."""
        if self.private is not None and self.private.view is not None:
            return self.private
        return self.public

    @property
    def embed(self) -> discord.Embed | None:
        """The embed everyone sees."""
        return self.public.embed

    @property
    def buttons(self) -> list[tuple] | None:
        """The shown buttons, summarized."""
        return self.controls.buttons

    @property
    def view(self) -> discord.ui.View | None:
        """The view holding the shown buttons."""
        return self.controls.view

    @property
    def listening(self) -> bool:
        """Whether the shown buttons still respond to presses."""
        return self.view is not None and not self.view.is_finished()


def fake_interaction(screen: Screen, user: discord.Member | discord.User) -> AsyncMock:
    """Create an interaction whose responses update the screen."""
    ctx = screen.ctx
    inter = AsyncMock(spec=discord.Interaction)
    inter.user = user
    inter.guild = ctx.guild
    inter.channel = ctx.channel
    inter.response = AsyncMock(spec=discord.InteractionResponse)
    inter.response.is_done.return_value = False

    def responded[**P](record: Callable[P, Any]) -> Callable[P, Any]:
        """The response, after which the interaction has been answered."""

        def respond(*args: P.args, **kwargs: P.kwargs) -> Any:
            """Show the response and mark the interaction answered."""
            result = record(*args, **kwargs)
            inter.response.is_done.return_value = True
            return result

        return respond

    # Button presses edit the message the button is on
    inter.response.edit_message.side_effect = responded(
        lambda **kwargs: screen.controls.record(**kwargs)
    )
    inter.response.send_message.side_effect = responded(screen.record_ephemeral)
    inter.followup = AsyncMock(spec=discord.Webhook)
    inter.followup.send.side_effect = screen.record_ephemeral
    # The original interaction's response is the public message
    inter.edit_original_response.side_effect = screen.public.record
    inter.edit.side_effect = screen.public.record
    # py-cord gives a press the button's message. It edits through the channel
    # API, which can't find an ephemeral message.
    pressed = AsyncMock(spec=discord.Message)
    ephemeral = screen.private is not None and screen.controls is screen.private
    pressed.flags = discord.MessageFlags(ephemeral=ephemeral)
    if ephemeral:
        pressed.edit.side_effect = discord.NotFound(MagicMock(status=404), "Unknown Message")
    else:
        pressed.edit.side_effect = screen.public.record
    if screen.controls.view is not None:
        components = screen.controls.view.to_components()
        pressed.components = [_component_factory(cast(ComponentPayload, row)) for row in components]
    inter.message = pressed
    return inter


async def show(display: RollDisplay, update_channel=False) -> Screen:
    """Send the roll and return what's shown, optionally in a guild with an
    update channel."""
    assert display.ctx is not None, "Only new rolls can be shown"
    screen = Screen(display, display.ctx)
    original = fake_interaction(screen, display.owner)
    screen.command = original

    def post(
        *, title: str, message: str, embed: discord.Embed | None = None, **_: Any
    ) -> AsyncMock:
        sent = AsyncMock(spec=discord.Message)
        sent.id = 6
        sent.channel = MagicMock(spec=discord.TextChannel)
        sent.channel.id = 7
        posted = Message(handle=sent, title=title, content=message, embed=embed)
        sent.edit.side_effect = posted.record
        screen.update_channel.append(posted)
        return sent

    if update_channel:
        cast(AsyncMock, services.post_update).side_effect = post

    def respond(ephemeral=False, **kwargs: Any) -> AsyncMock:
        if not ephemeral:
            screen.public.handle = original
            screen.public.record(**kwargs)
            return original

        # A followup only the roller can see
        followup = AsyncMock(spec=discord.WebhookMessage)
        screen.private = Message(handle=followup)
        followup.edit.side_effect = screen.private.record
        screen.private.record(**kwargs)
        return followup

    # Edits through the channel, rather than the interaction, also change the public message
    channel_copy = AsyncMock(spec=discord.PartialMessage)
    channel_copy.edit.side_effect = screen.public.record
    public_message = cast(AsyncMock, inconnu.vr.rolldisplay.get_message).return_value
    public_message.channel.get_partial_message.return_value = channel_copy

    cast(AsyncMock, display.ctx.respond).side_effect = respond
    await display.display()
    if display.hide_dice:
        # RollDisplay refers to a hidden roll's public message through the channel
        screen.public.handle = channel_copy
    return screen


def press_interaction(
    screen: Screen,
    label: str,
    by: discord.Member | None = None,
    response_error: Exception | None = None,
) -> tuple[Button, AsyncMock]:
    """The pressed button and the press's interaction. A response error makes
    the press's response fail."""
    assert screen.view is not None and screen.buttons is not None, "No buttons are shown"
    labels = [summary[0] for summary in screen.buttons]
    assert label in labels, f"{label!r} isn't shown; buttons are {labels}"
    index = labels.index(label)
    assert not screen.buttons[index][2], f"{label!r} is disabled"

    button = cast(Button, screen.view.children[index])
    inter = fake_interaction(screen, by or screen.display.owner)
    inter.data = {"custom_id": button.custom_id, "component_type": button.type.value}
    inter.custom_id = button.custom_id
    inter.type = discord.InteractionType.component
    inter.view = None
    inter.client = restarted_client(screen)
    if response_error is not None:
        inter.response.edit_message.side_effect = response_error
    # A press's original response is the message with the buttons
    inter.edit.side_effect = screen.controls.record
    return button, inter


def restarted_client(screen: Screen) -> MagicMock:
    """The bot, which can refer to the roll's public message and report."""
    client = MagicMock(spec=discord.Client)

    def messageable(channel_id: int) -> MagicMock:
        channel = MagicMock(spec=discord.PartialMessageable)

        def partial_message(message_id: int) -> AsyncMock:
            handle = AsyncMock(spec=discord.PartialMessage)
            handle.jump_url = JUMP_URL
            if message_id == MESSAGE_ID:
                handle.edit.side_effect = screen.public.record
            else:
                assert screen.report is not None, "Only the report is in another channel"
                handle.edit.side_effect = screen.report.record
            return handle

        channel.get_partial_message.side_effect = partial_message
        return channel

    client.get_partial_messageable.side_effect = messageable
    return client


async def press(
    screen: Screen,
    label: str,
    by: discord.Member | None = None,
    response_error: Exception | None = None,
):
    """Press the shown button with the given label (by default, as the roll's
    owner). After a restart, the press restores the view."""
    button, inter = press_interaction(screen, label, by, response_error)
    if screen.restarted:
        await press_restored(screen, inter)
        return

    assert screen.view is not None
    assert screen.listening, "The buttons are no longer listening"

    # Mirrors py-cord's View dispatch, minus its error swallowing
    screen.view.message = inter.message
    if await screen.view.interaction_check(inter):
        await button.callback(inter)
    else:
        await screen.view.on_check_failure(inter)


async def press_restored(screen: Screen, *inters: AsyncMock):
    """Press buttons on a roll from before a restart, at once. Its character
    is loaded again, as the character manager would."""
    character = screen.display.character
    with patch.object(services.char_mgr, "fetchid", new_callable=AsyncMock, return_value=character):
        await asyncio.gather(*(restore.restore_press(inter) for inter in inters))

    screen.restarted = False
    if isinstance(screen.view, RollDisplay):
        screen.display = screen.view


async def restart(screen: Screen):
    """Restart the bot: the roll's view and the hunts it listens to are gone,
    and only its saved state remains."""
    assert screen.view is not None, "No buttons are shown"
    screen.view.stop()
    HUNT_LISTENERS.clear()
    guild = cast(MagicMock, screen.ctx.guild)
    guild.get_member.return_value = screen.display.owner
    screen.restarted = True


async def saved(screen: Screen) -> RollDisplayState:
    """The roll's saved state."""
    state = await RollDisplayState.get(screen.display.outcome.id)
    assert state is not None, "The roll wasn't saved"
    return state


async def press_reroll_failures(screen: Screen, by: discord.Member | None = None):
    """Press Re-Roll Failures."""
    await press(screen, "Re-Roll Failures", by)


async def press_max_crits(screen: Screen, by: discord.Member | None = None):
    """Press Max Crits."""
    await press(screen, "Max Crits", by)


async def press_avoid_messy(screen: Screen, by: discord.Member | None = None):
    """Press Avoid Messy."""
    await press(screen, "Avoid Messy", by)


async def press_risky_avoid(screen: Screen, by: discord.Member | None = None):
    """Press Risky Avoid."""
    await press(screen, "Risky Avoid", by)


async def press_mark_wp(screen: Screen, by: discord.Member | None = None):
    """Press Mark WP Use."""
    await press(screen, "Mark WP Use", by)


async def press_rouse(screen: Screen, by: discord.Member | None = None):
    """Press Rouse."""
    await press(screen, "Rouse", by)


async def press_rouse_reroll(screen: Screen, by: discord.Member | None = None):
    """Press Rouse w/ Reroll."""
    await press(screen, "Rouse w/ Reroll", by)


async def reroll(screen: Screen):
    """Re-roll failures, turning them into 10s."""
    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)


async def render(display: RollDisplay) -> discord.Embed:
    """Send the roll and return the embed shown."""
    screen = await show(display)
    assert screen.embed is not None
    return screen.embed


async def time_out(screen: Screen):
    """Let the shown buttons time out."""
    assert screen.view is not None, "No buttons are shown"
    await screen.view.on_timeout()


# Showing a roll


async def test_show_initial(ctx: AppCtx, owner: discord.Member):
    """The first send shows the embed and the reroll buttons."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))
    assert screen.embed is not None

    assert screen.embed.title == "FAILURE! (1)"
    assert screen.buttons == [
        ("Re-Roll Failures", PRIMARY, False, None),
        ("Max Crits", PRIMARY, False, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
    ]
    assert screen.listening


async def test_show_all_disabled_stops_listening(ctx: AppCtx, owner: discord.Member):
    """If no button can be pressed, the buttons stop listening right away."""
    screen = await show(make_display(ctx, owner, make_roll([10], [])))

    assert not screen.listening


async def test_show_wp_unavailable_stops_listening(ctx: AppCtx, owner: discord.Member):
    """The lone WP Unavailable button doesn't listen."""
    screen = await show(make_display(ctx, owner, make_roll([6], [], pool_str="Potence")))

    assert not screen.listening


async def test_show_wp_unavailable_with_surge_listens(ctx: AppCtx, owner: discord.Member):
    """Rouse buttons keep the view listening when WP is unavailable."""
    roll = make_roll([6], [], pool_str="Potence")
    display = make_display(ctx, owner, roll, comment="surge", character=make_char("vampire"))
    screen = await show(display)

    assert screen.listening


async def test_show_has_no_private_copy(ctx: AppCtx, owner: discord.Member):
    """Normal rolls are a single public message with the buttons."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))

    assert screen.private is None
    assert screen.public.buttons is not None


# Hidden rolls


async def test_show_hidden(ctx: AppCtx, owner: discord.Member):
    """Everyone sees the redacted roll without buttons. The roller privately
    gets the full roll and the buttons."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True))
    assert screen.embed is not None and screen.private is not None
    assert screen.private.embed is not None

    assert "Dice" not in field_map(screen.embed)
    assert screen.public.view is None
    assert screen.private.embed.title == screen.embed.title == "FAILURE! (1)"
    assert field_map(screen.private.embed)["Dice"] == "2"
    assert screen.private.buttons == [
        ("Re-Roll Failures", PRIMARY, False, None),
        ("Max Crits", PRIMARY, False, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
    ]


async def test_hidden_reroll_updates_both(ctx: AppCtx, owner: discord.Member):
    """A reroll updates the private copy and the public message. The buttons
    behave as on a normal roll."""
    shown = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))
    await reroll(shown)
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), hide_dice=True))
    await reroll(screen)
    assert screen.embed is not None and screen.private is not None
    assert screen.private.embed is not None

    assert screen.embed.title == screen.private.embed.title == "SUCCESS! (2)"
    assert "Dice" not in field_map(screen.embed)
    assert "Margin: 0" in field_map(screen.private.embed)
    assert screen.public.view is None
    assert screen.private.buttons == shown.buttons


async def test_hidden_reroll_after_public_deleted(ctx: AppCtx, owner: discord.Member):
    """Deleting the public message doesn't break the private copy's buttons."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True))
    deleted = discord.NotFound(MagicMock(status=404), "Unknown Message")
    screen.public.handle.edit.side_effect = deleted
    await reroll(screen)
    assert screen.private is not None and screen.private.embed is not None

    assert screen.private.embed.title == "SUCCESS! (2)"


async def test_hidden_reroll_after_token_expires(ctx: AppCtx, owner: discord.Member):
    """The public message still updates after the roll command's token expires
    (15 minutes), which presses can outlast by keeping the buttons alive."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True))
    assert screen.command is not None
    response = MagicMock(status=401, reason="Unauthorized")
    expired = discord.HTTPException(response, {"code": 50027, "message": "Invalid Webhook Token"})
    screen.command.edit.side_effect = expired
    screen.command.edit_original_response.side_effect = expired
    await reroll(screen)
    assert screen.embed is not None

    assert screen.embed.title == "SUCCESS! (2)"


async def test_hidden_timeout(ctx: AppCtx, owner: discord.Member):
    """Timing out disables the private copy's buttons."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True))
    await time_out(screen)
    assert screen.private is not None and screen.private.buttons is not None

    assert all(disabled for _, _, disabled, _ in screen.private.buttons)
    assert screen.public.view is None


async def test_hidden_timeout_after_press(ctx: AppCtx, owner: discord.Member):
    """A press doesn't stop the private copy's buttons from disabling on timeout."""
    roll = make_roll([6, 2], [], 2)
    display = make_display(ctx, owner, roll, character=make_char("vampire"), hide_dice=True)
    screen = await show(display)
    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    await time_out(screen)

    assert screen.private is not None and screen.private.buttons is not None
    assert all(disabled for _, _, disabled, _ in screen.private.buttons)


async def test_hidden_timeout_after_token_expires(ctx: AppCtx, owner: discord.Member):
    """The timeout handler runs even if the private copy can no longer be edited."""
    roll = make_roll([6, 2], [], 2)
    handler = AsyncMock()
    screen = await show(make_display(ctx, owner, roll, hide_dice=True, timeout=handler))
    assert screen.private is not None
    screen.private.handle.edit.side_effect = discord.HTTPException(
        MagicMock(status=401), "Invalid Webhook Token"
    )

    await time_out(screen)

    handler.assert_awaited_once_with(roll)


# Update channel reports


@pytest.mark.parametrize(
    "character,author", [(False, "tiltowait • DC 2"), (True, "Nadea Theron • DC 2")]
)
async def test_hidden_report(ctx: AppCtx, owner: discord.Member, character: bool, author: str):
    """Hidden rolls send the full roll to the update channel, with or without
    a character, linking to the public message."""
    char = make_char("vampire") if character else None
    roll = make_roll([6, 2], [], 2)
    display = make_display(ctx, owner, roll, "Hello", char, hide_dice=True)
    screen = await show(display, update_channel=True)
    assert screen.report is not None and screen.private is not None
    assert screen.report.embed is not None and screen.report.embed.author is not None
    assert screen.private.embed is not None

    assert screen.report.content == f"Hidden roll: {JUMP_URL}"
    assert screen.report.embed.to_dict() == screen.private.embed.to_dict()
    assert screen.report.embed.author.name == author
    assert field_map(screen.report.embed)["Dice"] == "2"


async def test_hidden_report_reroll(ctx: AppCtx, owner: discord.Member):
    """Rerolls update the report to the final outcome."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True), update_channel=True)
    await reroll(screen)
    assert screen.report is not None and screen.report.embed is not None

    assert screen.report.embed.title == "SUCCESS! (2)"
    assert (
        field_map(screen.report.embed)["Updates"]
        == "`Reroll:` Rerolling Failures from `Failure (1)`"
    )
    assert field_map(screen.report.embed)["Dice"] == "2"


@pytest.mark.parametrize(
    "error",
    [
        discord.NotFound(MagicMock(status=404), "Unknown Message"),
        discord.Forbidden(MagicMock(status=403), "Missing Access"),
    ],
)
async def test_hidden_report_unavailable_on_reroll(
    ctx: AppCtx, owner: discord.Member, error: discord.HTTPException
):
    """A deleted or inaccessible report doesn't break rerolls."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True), update_channel=True)
    assert screen.report is not None
    screen.report.handle.edit.side_effect = error
    await reroll(screen)
    assert screen.embed is not None

    assert screen.embed.title == "SUCCESS! (2)"


async def test_hidden_without_update_channel(ctx: AppCtx, owner: discord.Member):
    """Without an update channel, nothing is reported, and rerolls still work."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True))
    await reroll(screen)
    assert screen.embed is not None

    assert screen.report is None
    assert screen.embed.title == "SUCCESS! (2)"


async def test_shown_roll_not_reported(
    ctx: AppCtx, owner: discord.Member, mock_post_update: AsyncMock
):
    """Normal rolls don't go to the update channel."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)), update_channel=True)

    assert screen.report is None
    mock_post_update.assert_not_awaited()


async def test_hidden_dm_roll_not_reported(
    ctx: AppCtx, owner: discord.Member, mock_post_update: AsyncMock
):
    """DMs have no update channel."""
    cast(MagicMock, ctx).guild = None
    display = make_display(ctx, owner, make_roll([6, 2], [], 2), hide_dice=True)
    await show(display, update_channel=True)

    mock_post_update.assert_not_awaited()


# Ownership


async def test_press_by_non_owner(ctx: AppCtx, owner: discord.Member, intruder: discord.Member):
    """Only the roll's owner can press its buttons."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))
    buttons = screen.buttons

    await press_reroll_failures(screen, by=intruder)

    assert screen.ephemeral == ["This button doesn't belong to you!"]
    assert screen.embed is not None
    assert screen.embed.title == "FAILURE! (1)"
    assert screen.buttons == buttons
    assert screen.listening


@pytest.mark.parametrize("hide_dice", [False, True])
async def test_press_by_roller_for_player(
    ctx: AppCtx, owner: discord.Member, intruder: discord.Member, hide_dice: bool
):
    """An admin who rolls for a player can press the buttons. A hidden roll's
    buttons are only shown to them."""
    cast(MagicMock, ctx).user = intruder
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), hide_dice=hide_dice))

    await press_reroll_failures(screen, by=intruder)

    assert screen.ephemeral == []
    assert screen.display.state.buttons.rerolled


# Rerolls


@pytest.mark.parametrize(
    "press_strategy,label,descriptor",
    [
        (press_reroll_failures, "Re-Roll Failures", "Rerolling Failures"),
        (press_max_crits, "Max Crits", "Maximizing Criticals"),
        (press_avoid_messy, "Avoid Messy", "Avoiding Messy Critical"),
        (press_risky_avoid, "Risky Avoid", "Avoid Messy (Risky)"),
    ],
)
async def test_reroll_without_character(
    ctx: AppCtx, owner: discord.Member, press_strategy: PressHelper, label: str, descriptor: str
):
    """Without a character, the pressed button grays out and all buttons are disabled."""
    screen = await show(make_display(ctx, owner, make_roll([10, 2], [10], 1)))

    with patch("inconnu.d10", return_value=5):
        await press_strategy(screen)

    assert screen.embed is not None
    assert field_map(screen.embed)["Updates"] == f"`Reroll:` {descriptor} from `Messy Critical (4)`"

    expected = [
        (lbl, SECONDARY if lbl == label else PRIMARY, True, None)
        for lbl in ("Re-Roll Failures", "Max Crits", "Avoid Messy", "Risky Avoid")
    ]
    assert screen.buttons == expected
    assert not screen.listening


async def test_reroll_with_character(ctx: AppCtx, owner: discord.Member):
    """With a character, the reroll buttons are replaced by Mark WP Use."""
    display = make_display(ctx, owner, make_roll([6, 2], [], 2), character=make_char("vampire"))
    screen = await show(display)

    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    assert screen.embed is not None
    assert screen.embed.title == "SUCCESS! (2)"
    assert (
        field_map(screen.embed)["Updates"]
        == "`Reroll:` Rerolling Failures from `Failure (1)`\n`WP:` **Not Marked**"
    )
    assert screen.buttons == [("Mark WP Use", PRIMARY, False, None)]
    assert screen.listening


async def test_reroll_with_character_surging(ctx: AppCtx, owner: discord.Member):
    """Unused surge buttons carry over after a reroll."""
    display = make_display(
        ctx, owner, make_roll([6, 2], [], 2), comment="surge", character=make_char("vampire")
    )
    screen = await show(display)

    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    assert screen.buttons == [
        ("Mark WP Use", PRIMARY, False, None),
        ("Rouse", DANGER, False, None),
        ("Rouse w/ Reroll", DANGER, False, None),
    ]


@pytest.mark.parametrize("has_character", [False, True])
async def test_reroll_notifies_listener(ctx: AppCtx, owner: discord.Member, has_character: bool):
    """The listener receives the rerolled outcome."""
    char = make_char("vampire") if has_character else None
    roll = make_roll([6, 2], [], 2)
    listener = AsyncMock()
    screen = await show(make_display(ctx, owner, roll, character=char, listener=listener))

    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    listener.assert_awaited_once_with(ANY, char, roll)


# Willpower


@pytest.mark.parametrize("hide_dice", [False, True])
async def test_mark_wp(
    ctx: AppCtx,
    owner: discord.Member,
    mock_char_save: AsyncMock,
    mock_char_display: AsyncMock,
    hide_dice: bool,
):
    """Marking WP adds Superficial Willpower damage, updates every copy of the
    roll, and disables the button. Hidden rolls show the new Willpower privately."""
    char = make_char("vampire")
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, character=char, hide_dice=hide_dice))
    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    await press_mark_wp(screen)

    assert char.superficial_wp == 1
    mock_char_save.assert_awaited_once()
    mock_char_display.assert_awaited_once_with(
        ANY, char, title="Willpower Spent", owner=owner, fields=ANY, ephemeral=hide_dice
    )
    assert screen.embed is not None
    assert screen.embed.title == "SUCCESS! (2)"
    assert (
        field_map(screen.embed)["Updates"]
        == "`Reroll:` Rerolling Failures from `Failure (1)`\n`WP:` Marked"
    )
    if hide_dice:
        assert screen.private is not None and screen.private.embed is not None
        assert (
            field_map(screen.private.embed)["Updates"]
            == "`Reroll:` Rerolling Failures from `Failure (1)`\n`WP:` Marked"
        )
    assert screen.buttons == [("Mark WP Use", SECONDARY, True, None)]


@pytest.mark.parametrize("hide_dice", [False, True])
async def test_mark_wp_posts_update(
    ctx: AppCtx, owner: discord.Member, mock_get_message: AsyncMock, hide_dice: bool
):
    """Marking WP is posted to the update channel, linking to the public roll.
    A hidden roll's report shows it, too."""
    char = make_char("vampire")
    roll = make_roll([6, 2], [], 2)
    display = make_display(ctx, owner, roll, character=char, hide_dice=hide_dice)
    screen = await show(display, update_channel=True)
    await reroll(screen)
    await press_mark_wp(screen)

    wp_posts = [post for post in screen.update_channel if post.title == "Willpower Spent"]
    assert [post.content for post in wp_posts] == ["**Nadea Theron** spent Willpower on a reroll."]
    update = cast(AsyncMock, services.post_update).await_args
    assert update is not None
    assert update.kwargs["msg"] is mock_get_message.return_value

    if hide_dice:
        assert screen.report is not None and screen.report.embed is not None
        assert field_map(screen.report.embed)["Updates"].endswith("`WP:` Marked")


async def test_mark_wp_without_update_channel(ctx: AppCtx, owner: discord.Member):
    """Without an update channel, marking WP still works."""
    char = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=char))
    await reroll(screen)
    await press_mark_wp(screen)

    assert screen.update_channel == []
    assert char.superficial_wp == 1


# Surging


@pytest.mark.parametrize("hide_dice", [False, True])
@pytest.mark.parametrize(
    "press_surge,oblivion",
    [(press_rouse, False), (press_rouse_reroll, True)],
)
async def test_surge(
    ctx: AppCtx,
    owner: discord.Member,
    mock_rouse: AsyncMock,
    press_surge: PressHelper,
    oblivion: bool,
    hide_dice: bool,
):
    """Surging Rouses once, disables both surge buttons, and updates every copy
    of the roll. Hidden rolls show the Rouse privately."""
    char = make_char("vampire")
    roll = make_roll([6, 2], [], 2)
    display = make_display(ctx, owner, roll, "surge", char, hide_dice=hide_dice)
    screen = await show(display)
    assert screen.embed is not None
    assert field_map(screen.embed)["Updates"] == "`Surge:` **No Rouse**"

    await press_surge(screen)

    mock_rouse.assert_awaited_once_with(ANY, char, 1, "Surge", oblivion, ephemeral=hide_dice)
    assert char.log.surges == 1
    status = "Rouse Made w/ Re-roll" if oblivion else "Rouse Made"
    assert field_map(screen.embed)["Updates"] == f"`Surge:` {status}"
    assert screen.buttons == [
        ("Re-Roll Failures", PRIMARY, False, None),
        ("Max Crits", PRIMARY, False, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
        ("Rouse", SECONDARY, True, 1),
        ("Rouse w/ Reroll", SECONDARY, True, 1),
    ]
    assert screen.listening


async def test_surge_then_reroll(ctx: AppCtx, owner: discord.Member):
    """Used surges don't come back after a reroll."""
    display = make_display(
        ctx, owner, make_roll([6, 2], [], 2), comment="surge", character=make_char("vampire")
    )
    screen = await show(display)

    await press_rouse(screen)
    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    assert screen.buttons == [("Mark WP Use", PRIMARY, False, None)]


async def test_reroll_then_surge(ctx: AppCtx, owner: discord.Member, mock_rouse: AsyncMock):
    """Surging after a reroll leaves Mark WP Use available."""
    char = make_char("vampire")
    display = make_display(ctx, owner, make_roll([6, 2], [], 2), comment="surge", character=char)
    screen = await show(display)

    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)
    await press_rouse(screen)

    mock_rouse.assert_awaited_once_with(ANY, char, 1, "Surge", False, ephemeral=False)
    assert screen.buttons == [
        ("Mark WP Use", PRIMARY, False, None),
        ("Rouse", SECONDARY, True, None),
        ("Rouse w/ Reroll", SECONDARY, True, None),
    ]


# Timeouts


async def test_timeout(ctx: AppCtx, owner: discord.Member):
    """Timing out disables the buttons and reports the final outcome."""
    roll = make_roll([6, 2], [], 2)
    handler = AsyncMock()
    screen = await show(make_display(ctx, owner, roll, timeout=handler))

    await time_out(screen)

    assert screen.buttons == [
        ("Re-Roll Failures", PRIMARY, True, None),
        ("Max Crits", PRIMARY, True, None),
        ("Avoid Messy", PRIMARY, True, None),
        ("Risky Avoid", PRIMARY, True, None),
    ]
    handler.assert_awaited_once_with(roll)


async def test_timeout_after_reroll(ctx: AppCtx, owner: discord.Member):
    """Post-reroll buttons are disabled on timeout, and the handler gets the new outcome."""
    roll = make_roll([6, 2], [], 2)
    handler = AsyncMock()
    display = make_display(ctx, owner, roll, character=make_char("vampire"), timeout=handler)
    screen = await show(display)
    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    await time_out(screen)

    assert screen.buttons == [("Mark WP Use", PRIMARY, True, None)]
    handler.assert_awaited_once_with(roll)
    assert roll.is_successful


# Stats


async def test_stats_logged(ctx: AppCtx, owner: discord.Member, mock_log_roll: AsyncMock):
    """The first display logs the message ID; rerolls log without one."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, comment="Hi"))

    mock_log_roll.assert_awaited_once_with(
        2, 3, owner.id, MESSAGE_ID, None, roll, "Hi", hidden=False
    )

    with patch("inconnu.d10", return_value=10):
        await press_reroll_failures(screen)

    assert mock_log_roll.await_count == 2
    mock_log_roll.assert_awaited_with(2, 3, owner.id, None, None, roll, "Hi", hidden=False)


async def test_stats_logged_in_dm(
    ctx: AppCtx, owner: discord.Member, mock_log_roll: AsyncMock, mock_get_message: AsyncMock
):
    """DM rolls are logged without guild, channel, or message IDs."""
    cast(MagicMock, ctx).guild = None
    roll = make_roll([6, 2], [], 2)
    await show(make_display(ctx, owner, roll))

    mock_log_roll.assert_awaited_once_with(
        None, None, owner.id, None, None, roll, None, hidden=False
    )
    mock_get_message.assert_not_awaited()


async def test_stats_hidden(
    ctx: AppCtx, owner: discord.Member, mock_log_roll: AsyncMock, mock_get_message: AsyncMock
):
    """Hidden rolls are logged as hidden, with the public message, so its
    deletion still toggles stats."""
    roll = make_roll([6, 2], [], 2)
    screen = await show(make_display(ctx, owner, roll, hide_dice=True))

    mock_get_message.assert_awaited_once_with(screen.command)
    mock_log_roll.assert_awaited_once_with(
        2, 3, owner.id, MESSAGE_ID, None, roll, None, hidden=True
    )


# Restarts


@pytest.fixture(autouse=True)
def clear_hunt_listeners() -> Iterator[None]:
    """Keep hunt listeners from leaking between tests."""
    yield
    HUNT_LISTENERS.clear()


async def test_shown_roll_saved(ctx: AppCtx, owner: discord.Member):
    """Showing a roll saves what a restart needs to rebuild it."""
    character = make_char("vampire")
    roll = make_roll([6, 2], [1], 2, pool_str="Strength + Brawl")
    screen = await show(make_display(ctx, owner, roll, comment="Hi", character=character))

    state = await saved(screen)
    assert state.roll == roll.to_state()
    assert state.comment == "Hi"
    assert state.character == character.id
    assert state.owner == owner.id
    assert state.roller == owner.id
    assert state.guild == 2
    assert state.public is not None
    assert (state.public.channel, state.public.message) == (3, MESSAGE_ID)
    assert not state.buttons.rerolled


async def test_press_saved(ctx: AppCtx, owner: discord.Member):
    """Each press saves the roll's new state."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))
    before = (await saved(screen)).last_pressed

    await reroll(screen)

    state = await saved(screen)
    assert state.buttons.rerolled
    assert state.roll.normal == [6, 10]
    assert state.roll.strategy == "failures"
    assert state.last_pressed > before


async def test_failed_response_undoes_press(
    ctx: AppCtx, owner: discord.Member, mock_log_roll: AsyncMock, mock_char_save: AsyncMock
):
    """If the press's response fails, the roll is as it was: nothing is saved,
    logged, or marked."""
    character = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=character))
    await reroll(screen)
    error = discord.NotFound(
        MagicMock(spec=aiohttp.ClientResponse, status=404), "Unknown interaction"
    )

    with pytest.raises(discord.NotFound):
        await press(screen, "Mark WP Use", response_error=error)

    assert not screen.display.state.buttons.wp_marked
    assert not (await saved(screen)).buttons.wp_marked
    assert character.superficial_wp == 0
    mock_char_save.assert_not_awaited()

    # The roll can still be pressed
    await press_mark_wp(screen)
    assert screen.display.state.buttons.wp_marked


async def test_failed_reroll_response_keeps_dice(ctx: AppCtx, owner: discord.Member):
    """An undone reroll restores the original dice."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))
    error = discord.NotFound(
        MagicMock(spec=aiohttp.ClientResponse, status=404), "Unknown interaction"
    )

    with patch("inconnu.d10", return_value=10), pytest.raises(discord.NotFound):
        await press(screen, "Re-Roll Failures", response_error=error)

    assert screen.display.outcome.normal.dice == [6, 2]
    assert screen.display.outcome.strategy is None
    assert screen.display.state.roll.normal == [6, 2]


async def test_failed_save_is_logged(ctx: AppCtx, owner: discord.Member):
    """A failed save doesn't fail the press, which the user already sees."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))

    with (
        patch.object(RollDisplayState, "save", side_effect=PyMongoError("down")),
        patch.object(inconnu.vr.rolldisplay.logger, "exception") as mock_log,
    ):
        await reroll(screen)

    assert screen.embed is not None
    assert screen.embed.title == "SUCCESS! (2)"
    mock_log.assert_called_once()


async def test_restored_press(ctx: AppCtx, owner: discord.Member):
    """After a restart, a press rebuilds the roll and works as before."""
    character = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=character))
    await restart(screen)

    await reroll(screen)

    assert screen.embed is not None
    assert screen.embed.title == "SUCCESS! (2)"
    assert screen.buttons == [("Mark WP Use", PRIMARY, False, None)]
    assert screen.listening
    assert (await saved(screen)).buttons.rerolled


async def test_restored_press_then_live_press(
    ctx: AppCtx, owner: discord.Member, mock_char_save: AsyncMock
):
    """The rebuilt view takes later presses."""
    character = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=character))
    await restart(screen)
    await reroll(screen)

    await press_mark_wp(screen)

    assert screen.buttons == [("Mark WP Use", SECONDARY, True, None)]
    assert character.superficial_wp == 1
    mock_char_save.assert_awaited()


async def test_restored_after_reroll(ctx: AppCtx, owner: discord.Member):
    """A roll rerolled before the restart rebuilds with its rerolled dice."""
    character = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=character))
    await reroll(screen)
    await restart(screen)

    await press_mark_wp(screen)

    assert screen.embed is not None
    assert screen.embed.title == "SUCCESS! (2)"
    assert field_map(screen.embed)["Updates"] == (
        "`Reroll:` Rerolling Failures from `Failure (1)`\n`WP:` Marked"
    )


async def test_restored_hidden_roll(ctx: AppCtx, owner: discord.Member):
    """A rebuilt hidden roll still updates its public copy and report."""
    screen = await show(
        make_display(ctx, owner, make_roll([6, 2], [], 2), hide_dice=True), update_channel=True
    )
    await restart(screen)

    await reroll(screen)

    assert screen.private is not None and screen.private.embed is not None
    assert screen.private.embed.title == "SUCCESS! (2)"
    assert screen.embed is not None and screen.embed.title == "SUCCESS! (2)"
    assert screen.report is not None and screen.report.embed is not None
    assert screen.report.embed.to_dict() == screen.private.embed.to_dict()


async def test_restored_hidden_timeout(ctx: AppCtx, owner: discord.Member):
    """A rebuilt hidden roll still disables its private buttons on timeout,
    though the channel API can't edit them."""
    display = make_display(
        ctx, owner, make_roll([6, 2], [], 2), character=make_char("vampire"), hide_dice=True
    )
    screen = await show(display)
    await restart(screen)
    await reroll(screen)

    await time_out(screen)

    assert screen.private is not None and screen.private.buttons is not None
    assert all(disabled for _, _, disabled, _ in screen.private.buttons)


async def test_restored_spc_keeps_guild_icon(ctx: AppCtx, owner: discord.Member):
    """A rebuilt SPC roll keeps the guild icon, though the guild may not be
    cached yet, leaving only Discord's partial guild, without an icon."""
    char = make_char("vampire")
    char.user = VChar.SPC_OWNER
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=char))
    await restart(screen)
    cast(MagicMock, ctx.guild).icon = None

    await reroll(screen)

    assert screen.embed is not None and screen.embed.author is not None
    assert screen.embed.author.icon_url == GUILD_ICON


async def test_restored_press_by_non_owner(
    ctx: AppCtx, owner: discord.Member, intruder: discord.Member
):
    """A rebuilt roll still refuses others' presses."""
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2)))
    await restart(screen)

    await press_reroll_failures(screen, by=intruder)

    assert screen.ephemeral == ["This button doesn't belong to you!"]
    assert not (await saved(screen)).buttons.rerolled


async def test_restored_press_error_reported(ctx: AppCtx, owner: discord.Member):
    """Errors in a rebuilt roll's press reach the view's error handler."""
    character = make_char("vampire")
    screen = await show(
        make_display(ctx, owner, make_roll([6, 2], [], 2), comment="surge", character=character)
    )
    await restart(screen)
    error = RuntimeError("Rouse failed")

    with (
        patch("inconnu.misc.perform_rouse", new_callable=AsyncMock, side_effect=error),
        patch.object(RollDisplay, "on_error", new_callable=AsyncMock) as mock_on_error,
    ):
        await press_rouse(screen)

    mock_on_error.assert_awaited_once_with(error, ANY, ANY)


@pytest.mark.parametrize("cause", ["expired", "deleted", "character"])
async def test_restored_unavailable(ctx: AppCtx, owner: discord.Member, cause: str):
    """A roll that can't be rebuilt has expired: the user is told, and its
    buttons are disabled."""
    screen = await show(
        make_display(ctx, owner, make_roll([6, 2], [], 2), character=make_char("vampire"))
    )
    await restart(screen)
    later = datetime.now(UTC) + timedelta(seconds=ROLL_DISPLAY_TIMEOUT)
    clock = MagicMock(spec=datetime, wraps=datetime)
    clock.now.return_value = later if cause == "expired" else datetime.now(UTC)
    match cause:
        case "deleted":
            await (await saved(screen)).delete()
        case "character":
            screen.display.character = None

    # mongomock enforces the TTL index itself, so expiry moves the clock forward
    with patch("models.rolldisplaystate.datetime", clock):
        await press_reroll_failures(screen)

    assert screen.ephemeral == ["Sorry, that button has expired."]
    assert screen.buttons is not None
    assert all(disabled for _, _, disabled, _ in screen.buttons)
    assert not screen.listening
    assert screen.embed is not None and screen.embed.title == "FAILURE! (1)"


async def test_simultaneous_restored_presses(
    ctx: AppCtx, owner: discord.Member, mock_log_roll: AsyncMock
):
    """Presses that arrive together rebuild the roll once, and the second
    finds the roll already rerolled."""
    character = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=character))
    await restart(screen)
    _, first = press_interaction(screen, "Re-Roll Failures")
    _, second = press_interaction(screen, "Max Crits")
    load = RollDisplayState.get

    async def slow_load(oid: ObjectId) -> RollDisplayState | None:
        """Load the state over a network, letting the other press arrive."""
        await asyncio.sleep(0)
        return await load(oid)

    with (
        patch("inconnu.d10", return_value=10),
        patch.object(RollDisplayState, "get", side_effect=slow_load),
        patch.object(restore.logger, "info") as mock_info,
    ):
        await press_restored(screen, first, second)

    mock_info.assert_called_once_with("Restored roll {}", screen.display.outcome.id)
    assert mock_log_roll.await_count == 2  # The roll and one reroll
    assert screen.display.state.buttons.strategy == "reroll_failures"
    assert screen.buttons == [("Mark WP Use", PRIMARY, False, None)]


async def test_simultaneous_presses_rebuild_failure(ctx: AppCtx, owner: discord.Member):
    """If rebuilding fails, presses waiting on it fail too, without disabling
    the roll, and a later press rebuilds it."""
    character = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=character))
    await restart(screen)
    buttons = screen.buttons
    _, first = press_interaction(screen, "Re-Roll Failures")
    _, second = press_interaction(screen, "Max Crits")

    async def failed_load(_: ObjectId) -> RollDisplayState | None:
        """Time out over the network, letting the other press arrive."""
        await asyncio.sleep(0)
        raise PyMongoError("timed out")

    with (
        patch.object(RollDisplayState, "get", side_effect=failed_load),
        pytest.raises(PyMongoError),
    ):
        await press_restored(screen, first, second)

    assert screen.buttons == buttons
    second.response.edit_message.assert_not_awaited()
    assert not restore._rebuilding

    screen.restarted = True
    await reroll(screen)
    assert screen.buttons == [("Mark WP Use", PRIMARY, False, None)]


async def test_restored_failed_hunt(ctx: AppCtx, owner: discord.Member):
    """A failed hunt rebuilt after a restart still shows the Slake menu when
    rerolled into success."""
    character = make_char("vampire", hunger=3)
    listener = partial(MACRO_ROLL.reroll_listener, ephemeral=False)
    display = make_display(
        ctx,
        owner,
        make_roll([6, 2], [], 2),
        character=character,
        listener=listener,
        timeout=MACRO_ROLL.remove_hunt_listener,
        hunt=True,
    )
    screen = await show(display)
    HUNT_LISTENERS[display.outcome.id] = None
    await restart(screen)

    with patch.object(MACRO_ROLL, "__slake", new_callable=AsyncMock) as mock_slake:
        await reroll(screen)

    mock_slake.assert_awaited_once_with(ANY, character, None, False)
    assert display.outcome.id not in HUNT_LISTENERS


async def test_restored_hunt_refused_press(
    ctx: AppCtx, owner: discord.Member, intruder: discord.Member
):
    """A refused press on a rebuilt hunt leaves no listener behind, since its
    view never registers to time out."""
    listener = partial(MACRO_ROLL.reroll_listener, ephemeral=False)
    display = make_display(
        ctx,
        owner,
        make_roll([6, 2], [], 2),
        character=make_char("vampire", hunger=3),
        listener=listener,
        timeout=MACRO_ROLL.remove_hunt_listener,
        hunt=True,
    )
    screen = await show(display)
    await restart(screen)

    await press_reroll_failures(screen, by=intruder)

    assert screen.ephemeral == ["This button doesn't belong to you!"]
    assert not HUNT_LISTENERS


async def test_restored_stale_state_refuses_others(
    ctx: AppCtx, owner: discord.Member, intruder: discord.Member
):
    """If a save failed, the saved state is behind the message. Others can't
    make the rebuilt roll show it, which would turn spent buttons back on."""
    character = make_char("vampire")
    screen = await show(make_display(ctx, owner, make_roll([6, 2], [], 2), character=character))
    before = (await saved(screen)).model_copy(deep=True)
    await reroll(screen)
    await before.replace()  # As if the reroll's save had failed
    await restart(screen)
    buttons = screen.buttons

    await press_mark_wp(screen, by=intruder)

    assert screen.ephemeral == ["This button doesn't belong to you!"]
    assert screen.buttons == buttons


async def test_restored_hunt_moved_on(ctx: AppCtx, owner: discord.Member):
    """A rebuilt hunt that only shows where the roll is still listens, so a
    later reroll into success shows the Slake menu."""
    character = make_char("vampire", hunger=3)
    display = make_display(
        ctx,
        owner,
        make_roll([6, 2], [], 2),
        character=character,
        listener=partial(MACRO_ROLL.reroll_listener, ephemeral=False),
        timeout=MACRO_ROLL.remove_hunt_listener,
        hunt=True,
    )
    screen = await show(display)
    await restart(screen)
    _, inter = press_interaction(screen, "Re-Roll Failures")
    inter.custom_id = f"roll:{display.outcome.id}:gone"  # A button the roll no longer has

    await press_restored(screen, inter)
    assert display.outcome.id in HUNT_LISTENERS

    with patch.object(MACRO_ROLL, "__slake", new_callable=AsyncMock) as mock_slake:
        await reroll(screen)

    mock_slake.assert_awaited_once_with(ANY, character, None, False)


async def test_restored_hunt_failed_response(ctx: AppCtx, owner: discord.Member):
    """A rebuilt hunt whose press fails to respond never registers to time
    out, so its listener is removed then."""
    display = make_display(
        ctx,
        owner,
        make_roll([6, 2], [], 2),
        character=make_char("vampire", hunger=3),
        listener=partial(MACRO_ROLL.reroll_listener, ephemeral=False),
        timeout=MACRO_ROLL.remove_hunt_listener,
        hunt=True,
    )
    screen = await show(display)
    await restart(screen)
    error = discord.NotFound(MagicMock(spec=aiohttp.ClientResponse, status=404), "Unknown")

    with patch.object(RollDisplay, "on_error", new_callable=AsyncMock) as mock_on_error:
        await press(screen, "Re-Roll Failures", response_error=error)

    mock_on_error.assert_awaited_once_with(error, ANY, ANY)
    assert not HUNT_LISTENERS


@pytest.mark.parametrize(
    "custom_id,component,live,handled",
    [
        ("roll:0123456789abcdef01234567:wp", True, False, True),
        ("roll:0123456789abcdef01234567:wp", True, True, False),
        ("roll:0123456789abcdef01234567:wp", False, False, False),
        ("roll:nonsense:wp", True, False, False),
        ("help-menu", True, False, False),
    ],
)
async def test_handle_orphan(custom_id: str, component: bool, live: bool, handled: bool):
    """Only presses on roll buttons that no live view took are restored."""
    inter = MagicMock(spec=discord.Interaction)
    inter.custom_id = custom_id
    inter.type = (
        discord.InteractionType.component
        if component
        else discord.InteractionType.application_command
    )
    inter.view = MagicMock(spec=RollDisplay) if live else None

    with patch.object(restore, "restore_press", new_callable=AsyncMock) as mock_restore:
        assert await restore.handle_orphan(inter) is handled

    assert mock_restore.await_count == int(handled)


async def test_handle_orphan_logs_rebuild_failure():
    """A failure to rebuild the roll is logged, and the press counts as handled."""
    inter = MagicMock(spec=discord.Interaction)
    inter.custom_id = "roll:0123456789abcdef01234567:wp"
    inter.type = discord.InteractionType.component
    inter.view = None

    with (
        patch.object(restore, "restore_press", side_effect=PyMongoError("down")),
        patch.object(restore.logger, "exception") as mock_log,
    ):
        assert await restore.handle_orphan(inter)

    mock_log.assert_called_once()
