"""misc/mend.py - Mend Superficial damage."""

from typing import NamedTuple

import errors
import inconnu
import services
import ui
from constants import ROUSE_FAIL_COLOR, Damage
from ctx import AppCtx, AppResponse
from models import VChar
from services.haven import haven
from utils import get_message
from utils.urls import docs_url

__HELP_URL = docs_url("command-reference/gameplay-shortcuts#mend")


class MendOutcome(NamedTuple):
    """The outcome of mending Superficial Health damage."""

    mended: int
    rouse: bool  # Whether the Rouse Check passed (non-vampires don't Rouse)
    frenzy: bool
    dice: list[int]  # The Rouse die, for vampires


def _can_mend(character: VChar):
    """Raises an error if the character has no superficial health damage."""
    if character.superficial_hp == 0:
        raise errors.CharacterError(f"{character.name} has no damage to mend.")


@haven(
    __HELP_URL,
    _can_mend,
    "None of your characters have any damage to mend! Did you mean `/aggheal`?",
)
async def mend(ctx: AppCtx, character: VChar):
    """Mend damage on a character OR the user's only character."""
    if character.superficial_hp == 0:
        await ctx.respond(
            f"**{character.name}** has no Superficial damage to mend!", ephemeral=True
        )
        return

    outcome = mend_superficial(character)
    await character.save_changes()

    inter = await __display_outcome(ctx, character, outcome)
    msg = await get_message(inter)
    await services.post_update(
        ctx=ctx,
        character=character,
        title="Damage Mended",
        message=mend_update_message(character, outcome),
        msg=msg,
    )


def mend_update_message(character: VChar, outcome: MendOutcome) -> str:
    """The update channel's summary of a mend."""
    update_msg = f"Mended `{outcome.mended}` Superficial Damage.\n"
    update_msg += f"`{character.superficial_hp}` remaining."

    if character.is_vampire:
        if outcome.rouse:
            update_msg += " No Hunger gain."
        else:
            update_msg += f" Gained `1` Hunger (now at `{character.hunger}`)."

    if outcome.frenzy:
        update_msg += "\nMust make a frenzy check at DC 4."

    return update_msg


async def __display_outcome(ctx: AppCtx, character: VChar, outcome: MendOutcome) -> AppResponse:
    """Display the results of the mend."""
    title = f"Mended {outcome.mended} damage"
    fields = [("Health", inconnu.character.DisplayField.HEALTH)]

    footer = None
    color = None
    view = None

    if character.is_vampire:
        if outcome.rouse:
            success_text = "Success" if outcome.rouse else "Failure"
        else:
            success_text = "Failure"
            color = ROUSE_FAIL_COLOR

        title += f" | Rouse {success_text}"
        fields.append(("Hunger", inconnu.character.DisplayField.HUNGER))

        if outcome.frenzy:
            footer = "Rouse failure at Hunger 5!"
            view = ui.views.FrenzyView(character, 4, ctx.user.id)

    return await inconnu.character.display(
        ctx, character, title=title, fields=fields, footer=footer, view=view, color=color
    )


def mend_superficial(character: VChar) -> MendOutcome:
    """Mend the character's Superficial Health damage, with a Rouse Check for
    vampires, and log it. Doesn't save. The caller checks there's damage."""
    superficial = character.superficial_hp
    mending = min(character.mend_amount, superficial)
    superficial -= mending
    aggravated = character.aggravated_hp
    unhurt = len(character.health) - superficial - aggravated

    track = Damage.NONE * unhurt + Damage.SUPERFICIAL * superficial + Damage.AGGRAVATED * aggravated
    character.health = track
    character.log.times_mended += 1

    if not character.is_vampire:
        return MendOutcome(mended=mending, rouse=True, frenzy=False, dice=[])

    die = inconnu.d10()
    rouse = die >= 6
    old_hunger = character.hunger
    if not rouse:
        frenzy = character.hunger == 5
        character.hunger += 1
    else:
        frenzy = False

    character.log.record_rouse(int(rouse), int(not rouse), character.hunger - old_hunger)
    return MendOutcome(mended=mending, rouse=rouse, frenzy=frenzy, dice=[die])
