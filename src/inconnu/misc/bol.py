"""misc/bol.py - Blush of Life shortcut command."""

import errors
import inconnu
from ctx import AppCtx
from models import VChar
from services.haven import haven
from utils.urls import docs_url

__HELP_URL = docs_url("command-reference/gameplay-shortcuts#bol")


def _can_blush(character: VChar):
    """Raises an exception if the character isn't capable of Blushing."""
    if not character.is_vampire:
        raise errors.CharacterError(f"{character.name} isn't a vampire!")


@haven(__HELP_URL, _can_blush, "None of your characters need to Blush.")
async def bol(ctx: AppCtx, character: VChar, ministry_alt: bool):
    """Perform a Blush of Life check based on the character's Humanity."""
    if character.is_thin_blood:
        # Thin-Bloods don't need to Blush. Their appearance depends on Humanity
        effective_humanity = max(9, character.humanity)
    else:
        effective_humanity = character.humanity

    if effective_humanity == 10:
        await ctx.respond(
            f"Blush of Life is unnecessary. **{character.name}** looks hale and healthy."
        )
    elif effective_humanity == 9:
        await ctx.respond(
            f"Blush of Life is unnecessary. **{character.name}** only looks a little sick."
        )
    else:
        msg = "Blush of Life"
        if ministry_alt:
            msg += " - Cold-Blooded bane"
            count = character.bane_severity
        else:
            count = 1

        character.blush()
        await inconnu.misc.rouse(
            ctx, character, count, msg, character.humanity == 8, oblivion=False
        )
        await character.save_changes()
