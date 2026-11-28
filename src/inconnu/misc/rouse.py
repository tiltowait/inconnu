"""misc/rouse.py - Perform rouse checks."""

import asyncio
from collections.abc import Collection
from typing import NamedTuple, cast

import discord

import constants
import errors
import inconnu
import services
import ui
from ctx import AppCtx, AppInvocation, AppResponse
from models import VChar
from services.haven import haven
from utils import get_message
from utils.text import pluralize
from utils.urls import docs_url, web_asset

__HELP_URL = docs_url("command-reference/gameplay-shortcuts#rouse")
GHOUL_ROUSE_TITLE = "Ghoul Rouse Damage"


class RouseOutcome(NamedTuple):
    """The results of a set of Rouse checks."""

    total: int
    successes: int
    failures: int
    stains: int
    frenzy: bool
    gain: int
    reroll: bool
    dice: list[tuple[int, ...]]  # Each check's faces: the first, then any re-roll


def _can_rouse(character: VChar):
    """Raises an error if the character is mortal."""
    if character.splat == "mortal":
        raise errors.CharacterError(f"{character.name} is a mortal.")


@haven(__HELP_URL, _can_rouse)
async def rouse(
    ctx: AppCtx,
    character: VChar,
    count: int,
    purpose: str | None,
    reroll: bool,
    oblivion: str | bool = "show",
    message: str | None = None,
    ephemeral=False,
):
    """Perform Rouse checks for the selected character and display the results.
    See perform_rouse() for the arguments."""
    await perform_rouse(ctx, character, count, purpose, reroll, oblivion, message, ephemeral)


async def perform_rouse(
    ctx: AppInvocation,
    character: VChar,
    count: int,
    purpose: str | None,
    reroll: bool,
    oblivion: str | bool = "show",
    message: str | None = None,
    ephemeral=False,
):
    """
    Perform Rouse checks for a character who's already been chosen, and display
    the results. Ghouls take Aggravated damage instead.
    Args:
        character (VChar): The vampire or ghoul making the checks
        count (int): The number of Rouse checks to make
        purpose (str | None): The reason for the Rouse
        reroll (bool): Whether failures should be re-rolled
        oblivion (str | bool, default "show"): Whether to "show" the Oblivion
            stains message, "apply" the stains, or neither (False)
        message (str | None): A message to display with the outcome
        ephemeral (bool, default False): Whether only the user sees the outcome
    """
    if character.splat == "ghoul":
        await __damage_ghoul(ctx, character, ephemeral)
    else:
        # Vampire. Characters only exist in guilds.
        guild = cast(discord.Guild, ctx.guild)
        outcome = await __rouse_roll(guild, character, count, reroll)
        degen_damage = 0
        if oblivion == "apply" and outcome.stains > 0:
            degen_damage = character.add_stains(outcome.stains, log=True)

        update_msg = rouse_update_message(character, outcome)

        inter, _ = await asyncio.gather(
            __display_outcome(
                ctx, character, outcome, purpose, oblivion, degen_damage, message, ephemeral
            ),
            character.save_changes(),
        )
        msg = await get_message(inter)

        if character.hunger >= 4:
            color = constants.ROUSE_FAIL_COLOR
        else:
            color = None

        await services.post_update(
            ctx=ctx,
            msg=msg,
            character=character,
            title="Rouse Check",
            message=update_msg,
            color=color,
        )


def rouse_update_message(character: VChar, outcome: RouseOutcome) -> str:
    """The update channel's summary of a vampire's Rouse checks."""
    update_msg = f"**{character.name}** "
    if outcome.failures and outcome.frenzy:
        update_msg += (
            "__failed__ a Rouse check at Hunger `5`. "
            "Torpor if awakening; otherwise, a frenzy check."
        )
    elif outcome.failures:
        update_msg += f"__failed__ a Rouse check. Hunger is now `{character.hunger}`."
    elif outcome.frenzy:
        update_msg += "__passed__ a Rouse check at Hunger `5`, but must make a frenzy check."
    else:
        update_msg += f"__passed__ a Rouse check. Hunger remains `{character.hunger}`."
    return update_msg


def __make_title(outcome: RouseOutcome) -> str:
    """Create the title for the output message."""
    if outcome.total == 1:
        title = "Rouse Success" if outcome.successes == 1 else "Rouse Failure"
    else:
        successes = pluralize(outcome.successes, "success")
        failures = pluralize(outcome.failures, "failure")
        title = f"Rouse: {successes}, {failures}"

    return title


async def __display_outcome(
    ctx: AppInvocation,
    character: VChar,
    outcome: RouseOutcome,
    purpose: str | None,
    oblivion: str | bool,
    degen_damage: int,
    message: str | None,
    ephemeral: bool,
) -> AppResponse:
    """Process the rouse result and display to the user. Applied Oblivion
    Stains may have dealt degen_damage Aggravated Willpower damage."""
    title = __make_title(outcome)

    if "ailure" in title and "0 fail" not in title:
        color = constants.ROUSE_FAIL_COLOR
        thumbnail = web_asset("hunger-filled.webp")
    else:
        color = None
        thumbnail = web_asset("hunger-unfilled.webp")

    if outcome.frenzy:
        if outcome.failures > 0:
            custom = [
                ("Hunger 5 Rouse Failure", "If awakening: Torpor. Otherwise: Roll for frenzy!")
            ]
        else:
            custom = [("Hunger 5 Rouse Check", "Roll for frenzy!")]
    else:
        custom = None

    footer = []
    fields = [
        ("New Hunger" if "ailure" in title else "Hunger", inconnu.character.DisplayField.HUNGER)
    ]

    if purpose is not None:
        footer.append(purpose)
    if outcome.reroll:
        footer.append("Re-rolling failures")
    if outcome.stains > 0:
        stains_txt = pluralize(outcome.stains, "stain")

        if oblivion == "show":
            footer.append(f"If this was an Oblivion roll, gain {stains_txt}!")
        elif oblivion == "apply":
            fields.append((f"Gain {stains_txt}", inconnu.character.DisplayField.HUMANITY))
            if degen_damage > 0:
                fields.append(("Willpower", inconnu.character.DisplayField.WILLPOWER))
                footer.append(f"Degeneration! +{degen_damage} Aggravated Willpower damage.")

    footer = "\n".join(footer)

    view = ui.views.FrenzyView(character, 4, ctx.user.id) if outcome.frenzy else None

    return await inconnu.character.display(
        ctx,
        character,
        title=title,
        footer=footer,
        message=message,
        fields=fields,
        custom=custom,
        color=color,
        thumbnail=thumbnail,
        view=view,
        ephemeral=ephemeral,
    )


async def __damage_ghoul(ctx: AppInvocation, ghoul: VChar, ephemeral: bool):
    """Apply Aggravated damage to a ghoul, display, and report it."""
    ghoul.set_aggravated_hp(ghoul.aggravated_hp + 1)
    inter = await inconnu.character.display(
        ctx,
        ghoul,
        title=GHOUL_ROUSE_TITLE,
        message="Ghouls take Aggravated damage instead of making a Rouse check.",
        fields=[("Health", inconnu.character.DisplayField.HEALTH)],
        footer="V5 Core, p.234",
        ephemeral=ephemeral,
    )
    await ghoul.save_changes()

    msg = await get_message(inter)
    await services.post_update(
        ctx=ctx,
        msg=msg,
        character=ghoul,
        title=GHOUL_ROUSE_TITLE,
        message=ghoul_rouse_update_message(ghoul),
    )


def ghoul_rouse_update_message(ghoul: VChar) -> str:
    """The update channel's summary of a ghoul's Rouse damage."""
    return f"**{ghoul.name}** took `1` Aggravated Health damage instead of a Rouse check."


async def __rouse_roll(
    guild: discord.Guild, character: VChar, rolls: int, reroll: bool
) -> RouseOutcome:
    """Perform a Rouse roll, counting the guild's Oblivion stain faces."""
    oblivion = await services.settings.oblivion_stains(guild)
    return roll_rouse_checks(character, rolls, reroll, oblivion)


def roll_rouse_checks(
    character: VChar, rolls: int, reroll: bool, oblivion: Collection[int] = ()
) -> RouseOutcome:
    """Make a vampire's Rouse checks, raising Hunger and logging them. Dice
    showing an oblivion face count as Stains."""
    successes = 0
    failures = 0
    stains = 0
    dice: list[tuple[int, ...]] = []

    for _ in range(rolls):
        die = inconnu.d10()
        if reroll and die < 6:
            first, die = die, inconnu.d10()
            dice.append((first, die))
        else:
            dice.append((die,))

        if die in oblivion:
            stains += 1

        if die >= 6:
            successes += 1
        else:
            failures += 1

    starting_hunger = character.hunger
    frenzy = starting_hunger == 5
    character.hunger += failures
    gain = character.hunger - starting_hunger

    character.log.record_rouse(successes, failures, gain)

    return RouseOutcome(
        total=rolls,
        successes=successes,
        failures=failures,
        stains=stains,
        frenzy=frenzy,
        gain=gain,
        reroll=reroll,
        dice=dice,
    )
