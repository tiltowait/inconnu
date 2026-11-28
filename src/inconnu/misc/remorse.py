"""misc/remorse.py - Perform a remorse check."""

from typing import NamedTuple

import errors
import inconnu
import services
from ctx import AppCtx, AppResponse
from models import VChar
from services.haven import haven
from utils import get_message
from utils.text import pluralize
from utils.urls import docs_url

__HELP_URL = docs_url("command-reference/gameplay-shortcuts#remorse")
REMORSE_FAIL_COLOR = 0x5E005E


class RemorseOutcome(NamedTuple):
    """The outcome of a Remorse roll."""

    remorseful: bool
    minimum: int
    dice: list[int]
    overrode: bool
    nominal: int
    lasombra_alt: bool


def _can_remorse(character: VChar):
    """Raise an exception if we have no stains."""
    if character.stains == 0:
        raise errors.CharacterError(f"{character.name} has no stains.")


@haven(__HELP_URL, _can_remorse, "None of your characters have any stains!")
async def remorse(ctx: AppCtx, character: VChar, minimum=1, lasombra_alt=False):
    """Perform a remorse check on a given character."""
    if character.stains == 0:
        await ctx.respond(f"{character.name} has no stains! No remorse necessary.", ephemeral=True)
        return

    outcome = remorse_roll(character, minimum, lasombra_alt)
    await character.save_changes()
    inter = await __display_outcome(ctx, character, outcome)
    await __report(ctx, inter, character, outcome.remorseful)


async def __display_outcome(ctx: AppCtx, character: VChar, outcome: RemorseOutcome) -> AppResponse:
    """Process the remorse result and display to the user."""
    title = "Remorse Success" if outcome.remorseful else "Remorse Fail"
    if outcome.remorseful:
        footer = "You keep the Beast at bay. For now."
        color = 0x7777FF
    else:
        footer = "The downward spiral continues ..."
        color = 0x5C0700

    if outcome.lasombra_alt:
        footer += f"\nLasombra alt bane: -{character.bane_severity} dice"

    if outcome.overrode:
        dice = pluralize(outcome.minimum, "die")
        footer += f"\nOverride: Rolled {dice} instead of {outcome.nominal}"

    footer += "\nDice: " + ", ".join(map(str, outcome.dice))

    return await inconnu.character.display(
        ctx,
        character,
        title=title,
        footer=footer,
        color=color,
        fields=[("Humanity", inconnu.character.DisplayField.HUMANITY)],
    )


def remorse_roll(character: VChar, minimum: int, lasombra_alt: bool) -> RemorseOutcome:
    """Perform a remorse roll, applying its outcome to the character."""
    unfilled = 10 - character.humanity - character.stains
    rolls = max(unfilled, minimum)
    if lasombra_alt:
        rolls = max(1, rolls - character.bane_severity)
    overrode = unfilled < minimum and minimum > 1
    nominal = unfilled if unfilled > 0 else 1
    successful = False

    dice = []
    for _ in range(rolls):
        throw = inconnu.d10()
        dice.append(throw)
        if throw >= 6:
            successful = True

    if not successful:
        character.humanity -= 1
        character.log.remorse_failures += 1
    else:
        character.stains = 0

    character.log.remorse_checks += 1

    return RemorseOutcome(
        remorseful=successful,
        minimum=minimum,
        dice=dice,
        overrode=overrode,
        nominal=nominal,
        lasombra_alt=lasombra_alt,
    )


async def __report(
    ctx: AppCtx,
    inter: AppResponse,
    character: VChar,
    remorseful: bool,
):
    """Generate the task to display the remorse outcome for the update channel."""
    msg = await get_message(inter)
    await services.post_update(
        ctx=ctx,
        msg=msg,
        character=character,
        title=remorse_update_title(remorseful),
        message=remorse_update_message(character, remorseful),
        color=None if remorseful else REMORSE_FAIL_COLOR,
    )


def remorse_update_title(remorseful: bool) -> str:
    """The update channel's title for a Remorse test."""
    return "Remorse Success" if remorseful else "Remorse Failure"


def remorse_update_message(character: VChar, remorseful: bool) -> str:
    """The update channel's description of a Remorse test."""
    if remorseful:
        verbed = "passed"
        humanity_str = f"Humanity remains at `{character.humanity}`."
    else:
        verbed = "failed"
        humanity_str = f"Humanity drops to `{character.humanity}`."
    return f"**{character.name}** {verbed} a Remorse test.\n{humanity_str}"
