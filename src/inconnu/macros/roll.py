"""macros/roll.py - Rolling character macros."""

import contextlib
from functools import partial
from typing import cast
from uuid import uuid4

import discord
from bson import ObjectId
from discord.ui import Button, View
from loguru import logger

import errors
import inconnu
import services
import ui
from ctx import AppCtx, AppInteraction, AppInvocation
from inconnu.macros import macro_common
from inconnu.misc import rouse
from inconnu.roll import Roll
from inconnu.vr import display_outcome, hidden_dice_allowed, perform_roll
from inconnu.vr.rolldisplay import RerollListener, TimeoutHandler
from models import ImpairmentCategory, VChar
from models.vchardocs import VCharMacro
from services.haven import Haven
from utils import get_avatar
from utils.urls import docs_url

type _HuntListeners = dict[ObjectId, _SlakeView | None]

__HUNT_LISTENERS: _HuntListeners = {}
__HELP_URL = docs_url("command-reference/macros#vm")


async def roll(
    ctx: AppCtx,
    syntax: str,
    char_name: str | None = None,
    *,
    impairment_category: ImpairmentCategory | None = None,
    hide_dice=False,
):
    """Roll a macro."""
    if not await hidden_dice_allowed(ctx, hide_dice):
        return

    try:
        # Get the basic macro details
        macro_name, modifiers = __normalize_syntax(syntax)

        if not macro_common.is_macro_name_valid(macro_name):
            await ui.embeds.error(
                ctx, "Macro names may only contain letters and underscores.", help=__HELP_URL
            )
            return

        # Get the character
        haven = Haven(
            ctx,
            character=char_name,
            char_filter=lambda c: c.find_macro(macro_name),
            tip=f"`/vm` `syntax:{syntax}` `character:CHARACTER`",
            help=__HELP_URL,
            errmsg=f"None of your characters have a macro named `{macro_name}`.",
        )
        character = await haven.fetch()

        # It is possible for the user to make a macro that does nothing. If so,
        # we will display an error message rather than let the bot time out.
        empty_macro = True

        macro = character.find_macro(macro_name)
        outcome: Roll | None = None

        if macro.pool:
            # Only roll if the macro has a pool
            empty_macro = False
            parameters = macro.pool + modifiers

            try:
                # Macros can contain hunger by default, but the user can override
                # Characters only exist in guilds
                guild = cast(discord.Guild, ctx.guild)
                max_hunger = await services.settings.max_hunger(guild)
                outcome = await perform_roll(
                    ctx,
                    character,
                    parameters,
                    max_hunger,
                    impairment_category=impairment_category,
                    default_hunger="current_hunger" if macro.hunger else "0",
                    default_difficulty=str(macro.difficulty),
                )
            except errors.TraitError as err:
                if isinstance(err, errors.TraitNotFound) and err.trait in macro.pool:
                    # The trait existed when the macro was saved, so it was deleted
                    msg = f"{character.name} has no trait `{err.trait}`. Perhaps you deleted it?"
                    await ui.embeds.error(ctx, msg, character=character.name)
                else:
                    # The player's modifiers are at fault
                    await ui.embeds.error(
                        ctx,
                        err,
                        character=character.name,
                        help=__HELP_URL,
                        view=ui.views.TraitsView(character, ctx.user),
                        ephemeral=True,
                    )
                return
            except (errors.RollError, ValueError) as err:
                # ValueErrors come from Roll's range checks (Hunger, Difficulty,
                # pool size), and their messages are better than "Unknown syntax".
                # The input shows what the player typed, since the error shows
                # the macro's pool instead of its name.
                await ui.embeds.error(
                    ctx,
                    err,
                    ("Your Input", f"/vm syntax:`{syntax}`"),
                    character=character.name,
                    help=__HELP_URL,
                )
                return

        # We show the rouse check first, because display_outcome() is blocking
        if await __rouse(ctx, character, macro, ephemeral=hide_dice):
            empty_macro = False

        if outcome is not None:
            await display_outcome(
                ctx,
                ctx.user,
                character,
                outcome,
                macro.comment,
                partial(reroll_listener, ephemeral=hide_dice),
                remove_hunt_listener,
                impairment_category=impairment_category,
                hide_dice=hide_dice,
                hunt=macro.hunt,
            )

            if macro.hunt:
                character.log.hunts += 1
                await character.save_changes()

                if outcome.is_successful:
                    await __slake(ctx, character, outcome, hide_dice)
                else:
                    __HUNT_LISTENERS[outcome.id] = None

        if empty_macro:
            await ui.embeds.error(
                ctx, f"Your `{macro.name}` macro is empty!", character=character.name
            )
        elif macro.name.lower() == "bol":
            logger.info("{}'s macro mimics Blush of Life", character.name)
            character.blush()
            await character.save_changes()

    except ValueError, SyntaxError:
        err = f"**Unknown syntax:** `{syntax}`"
        err += "\n**Usage:** `/vm <macro_name> [hunger] [difficulty]`"
        err += "\n\nYou may add simple math after `macro_name`."
        err += "\n `hunger` and `difficulty` are optional."
        await ui.embeds.error(ctx, err, help=__HELP_URL)
        return


async def __rouse(ctx: AppCtx, character: VChar, macro: VCharMacro, *, ephemeral: bool) -> bool:
    """Perform the macro's Rouse Checks, privately for hidden rolls."""
    if macro.rouses > 0:
        if macro.comment is not None:
            purpose = macro.comment
        else:
            purpose = f"{macro.name} macro"
        msg = "Hunger gained does not apply to the roll." if macro.pool else None

        await rouse(
            ctx,
            character,
            macro.rouses,
            purpose,
            macro.reroll_rouses,
            oblivion=macro.staining,
            message=msg,
            ephemeral=ephemeral,
        )
        return True

    # No Rouse checks made
    return False


async def reroll_listener(
    ctx: AppInteraction, character: VChar | None, outcome: Roll, ephemeral=False
):
    """Listens to roll events. Hidden rolls show the Slake menu privately."""
    character = cast(VChar, character)  # Macros always have a character
    if outcome.id in __HUNT_LISTENERS:
        menu = __HUNT_LISTENERS[outcome.id]
        if menu is None and outcome.is_successful:
            # They re-rolled into success
            await __slake(ctx, character, None, ephemeral)
        elif menu is not None and not outcome.is_successful:
            # They re-rolled into failure
            await menu.close()

        await remove_hunt_listener(outcome)


def restore_hunt(
    outcome: Roll, rerolled: bool, hide_dice: bool
) -> tuple[RerollListener, TimeoutHandler]:
    """After a restart, listen again to a hunt's roll, returning the listener
    and timeout handler for its rebuilt display. Only a failed hunt that hasn't
    been rerolled needs it: a reroll into success shows the Slake menu. A
    successful hunt's menu didn't survive the restart."""
    if not rerolled and not outcome.is_successful:
        __HUNT_LISTENERS[outcome.id] = None
    return partial(reroll_listener, ephemeral=hide_dice), remove_hunt_listener


async def remove_hunt_listener(outcome: Roll | None):
    """Stop listening for reroll events."""
    if outcome is not None and outcome.id in __HUNT_LISTENERS:
        del __HUNT_LISTENERS[outcome.id]


async def __slake(ctx: AppInvocation, character: VChar, outcome: Roll | None, ephemeral: bool):
    """Present a menu to slake Hunger."""
    if character.hunger > 0:
        # Show nothing if Hunger is 0
        embed = discord.Embed(
            title="Slake Hunger",
            description="Click a button below to slake Hunger.",
        )
        embed.set_author(
            name=ctx.user.display_name,
            icon_url=get_avatar(ctx.user),
        )
        embed.set_footer(
            text="Red indicates harmful drinks (p.212). Slaking to 0 Hunger kills the victim."
        )

        view = _SlakeView(ctx.user, character, outcome)
        await ctx.respond(embed=embed, view=view, ephemeral=ephemeral)

        if outcome is not None:
            __HUNT_LISTENERS[outcome.id] = view


def __normalize_syntax(syntax: str) -> tuple[str, list[str]]:
    """Split the macro name from the modifiers, Hunger, and Difficulty after
    it. The roll parser handles those along with the macro's pool."""
    tokens = inconnu.vr.RollParser.tokenize(syntax)
    if not tokens:
        raise SyntaxError("You must supply a macro name.")

    # The macro's pool is already joined, so only the modifiers need it
    return tokens[0], inconnu.vr.RollParser.join_words(tokens[1:])


class _SlakeView(View):
    """A View that allows the user to slake Hunger."""

    CANCEL_SLAKE = -1

    def __init__(
        self,
        owner: discord.Member | discord.User,
        character: VChar,
        outcome: Roll | None,
    ):
        super().__init__(timeout=600)
        self.owner = owner
        self.character = character
        self.buttons: dict[str, int] = {}
        self.drain_id = ""
        self.outcome = outcome

        for hunger in range(1, character.hunger + 1):
            # Red buttons denote harmful drinks (or full drain)
            if hunger == character.hunger:
                label = "Drain"
                button_style = discord.ButtonStyle.danger

                # They might have surged in the hunt, and pressing the rouse
                # button after this view is created can increase their Hunger.
                # Therefore, we set the Hunger slaked to 5, since the point of
                # this button is to drain all the way to 0.
                hunger = 5
            elif hunger > 2:
                label = str(hunger)
                button_style = discord.ButtonStyle.danger
            else:
                label = str(hunger)
                button_style = discord.ButtonStyle.primary

            custom_id = str(uuid4())
            self.buttons[custom_id] = hunger
            if label == "Drain":
                self.drain_id = custom_id

            button = Button(label=label, style=button_style, custom_id=custom_id, row=0)
            button.callback = self.callback
            self.add_item(button)

        custom_id = str(uuid4())
        self.buttons[custom_id] = _SlakeView.CANCEL_SLAKE

        cancel = Button(
            label="Don't Slake", style=discord.ButtonStyle.secondary, custom_id=custom_id, row=1
        )
        cancel.callback = self.callback
        self.add_item(cancel)

    async def callback(self, interaction: discord.Interaction):
        """Slake Hunger or cancel."""
        if interaction.user != self.owner:
            await interaction.response.send_message(
                "This button doesn't belong to you!", ephemeral=True
            )
            return

        self.stop()
        custom_id = cast(str, interaction.custom_id)  # Button presses always have one
        slake_amount = self.buttons[custom_id]

        # Once they've chosen, a reroll into failure shouldn't delete the result
        await remove_hunt_listener(self.outcome)

        if slake_amount == _SlakeView.CANCEL_SLAKE or self.character.hunger == 0:
            # Through the interaction, because the menu might be ephemeral
            await interaction.response.defer()
            await interaction.delete_original_response()
        else:
            # await interaction.message.delete()
            if custom_id == self.drain_id:
                # Before slaking, so its save includes this
                self.character.log.num_victims_drained += 1
            inter = cast(AppInteraction, interaction)
            await inconnu.misc.perform_slake(inter, self.character, slake_amount, edit_message=True)
            await inconnu.reference.resonance(inter, character=self.character.name)

    async def close(self):
        """Stop listening and delete the menu, which might be ephemeral."""
        self.stop()  # A stopped view never times out
        if self.message is None:
            return
        # Someone else, such as a mod, may have deleted it already
        with contextlib.suppress(discord.NotFound):
            await self.message.delete()

    async def on_timeout(self):
        """Delete the menu."""
        await self.close()
        await remove_hunt_listener(self.outcome)
