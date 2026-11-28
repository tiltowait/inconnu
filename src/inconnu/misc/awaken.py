"""misc/awake.py - Automate the awakening bookkeeping."""

import discord
from loguru import logger

import constants
import inconnu
from ctx import AppCtx
from models import BlushState, VChar
from services.haven import haven
from utils.urls import docs_url

__HELP_URL = docs_url("command-reference/gameplay-shortcuts#awaken")


@haven(__HELP_URL)
async def awaken(ctx: AppCtx, character: VChar):
    """Perform a Rouse check and heal Superficial Willpower damage."""
    message = "**Awakening:**"
    recovery = []

    # First, heal Superficial Willpower damage
    recovered = min(character.superficial_wp, character.willpower_recovery)
    recovery.append(f"sw=-{recovered}")
    color = None

    if recovered > 0:
        message += f"\nRecovered **{recovered}** Willpower."

    if character.is_vampire:
        old_hunger = character.hunger
        rouse_success = inconnu.d10() >= 6
        if rouse_success:
            message += "\n**No** Hunger gain."
        else:
            message += "\nRouse failure. "
            color = discord.Color(constants.ROUSE_FAIL_COLOR)

            if character.hunger == 5:
                message += "**Enter torpor!**"
            else:
                character.hunger += 1
                message += f"Increase Hunger to **{character.hunger}**."

        character.log.record_rouse(
            int(rouse_success), int(not rouse_success), character.hunger - old_hunger
        )
    else:
        stamina = character.find_trait("Stamina").rating
        if character.is_ghoul:
            stamina *= 2
        recovered = min(character.superficial_hp, stamina)

        if recovered > 0:
            message += f"\nRecovered **{recovered}** Health."
            recovery.append(f"sh=-{recovered}")

    character.log.times_awakened += 1

    # If a vampire awakens, we want to turn off its blush. N/A is left
    # alone. A character who no longer needs to Blush becomes N/A.
    if character.header.blush == BlushState.ON:
        logger.debug("AWAKEN: {} is no longer Blushed", character.name)
        character.reset_blush()
    else:
        logger.debug("AWAKEN: {} isn't Blushed; header unchanged", character.name)

    # The update function will commit for us
    await inconnu.character.update(
        ctx,
        parameters=" ".join(recovery),
        character=character,
        color=color,
        update_message=message,
    )
