"""interface/macros.py - Macro command interface."""

from typing import TYPE_CHECKING

import discord
from discord import option
from discord.commands import OptionChoice, SlashCommandGroup, slash_command

import inconnu
from ctx import AppCtx
from inconnu.options import char_option, dice_option, impairment_option
from interface import CommandCog
from models import ImpairmentCategory
from utils.urls import docs_url
from utils.validation import MAX_MACRO_COMMENT_LENGTH, MAX_MACRO_NAME_LENGTH, MAX_MACRO_ROUSES

if TYPE_CHECKING:
    from bot import InconnuBot


class Macros(CommandCog, name="Macros"):  # pyright: ignore[reportCallIssue, reportGeneralTypeIssues]
    """Save and roll frequently used pools."""

    docs = {"Documentation": docs_url("command-reference/macros")}

    @slash_command(contexts={discord.InteractionContextType.guild})
    @option("syntax", description="The macro to roll, plus Hunger and Difficulty")
    @char_option()
    @impairment_option()
    @dice_option()
    async def vm(
        self,
        ctx: AppCtx,
        syntax: str,
        character: str,
        impairment_category: str | None,
        dice: str,
    ):
        """Roll a macro. You may modify the pool, Hunger, and Difficulty on the fly."""
        await inconnu.macros.roll(
            ctx,
            syntax,
            character,
            impairment_category=ImpairmentCategory.from_option(impairment_category),
            hide_dice=dice == "hide",
        )

    # Macros command group

    macro = SlashCommandGroup(
        "macro",
        "Macro commands.",
        contexts={discord.InteractionContextType.guild},
    )

    @macro.command(name="create")
    @option(
        "name",
        description=(
            f"The macro's name: letters and underscores, up to {MAX_MACRO_NAME_LENGTH} characters"
        ),
    )
    @option(
        "pool", description="The dice pool, as in /roll. May be 0 if the macro makes Rouse checks"
    )
    @option(
        "hunger",
        description="Whether the roll should use the character's current Hunger",
        choices=[OptionChoice("Yes", 1), OptionChoice("No", 0)],
    )
    @option(
        "difficulty",
        description="The default difficulty (may be overridden when rolled)",
        min_value=0,
    )
    @option(
        "rouses",
        description="The number of Rouse checks (default 0)",
        choices=inconnu.options.ratings(0, MAX_MACRO_ROUSES),
        default=0,
    )
    @option(
        "reroll_rouses",
        description="Whether to re-roll Rouse checks (default no)",
        choices=[OptionChoice("Yes", 1), OptionChoice("No", 0)],
        default=0,
    )
    @option(
        "staining",
        description="Whether the Rouse checks can give an Oblivion Stain",
        choices=[OptionChoice("Yes", "apply"), OptionChoice("No", "show")],
        default="show",
    )
    @option(
        "hunt",
        description="Make it a hunt macro that lets you slake if successful",
        choices=[OptionChoice("Yes", 1), OptionChoice("No", 0)],
        default=0,
    )
    @option(
        "comment",
        description=(
            f"A comment to display with the roll, up to {MAX_MACRO_COMMENT_LENGTH} characters"
        ),
        required=False,
    )
    @char_option()
    async def macro_create(
        self,
        ctx: AppCtx,
        name: str,
        pool: str,
        hunger: int,
        difficulty: int,
        rouses: int,
        reroll_rouses: int,
        staining: str,
        hunt: int,
        comment: str,
        character: str,
    ):
        """Create a macro."""
        await inconnu.macros.create(
            ctx,
            character,
            name,
            pool,
            bool(hunger),
            difficulty,
            rouses,
            bool(reroll_rouses),
            staining,
            bool(hunt),
            comment,
        )

    @macro.command(name="list")
    @char_option()
    async def macro_list(
        self,
        ctx: AppCtx,
        character: str,
    ):
        """List a character's macros."""
        await inconnu.macros.show(ctx, character)

    @macro.command(name="update")
    @option("macro", description="The macro's name")
    @option("parameters", description="The update parameters (see /help macros)")
    @char_option("The character who owns the macro")
    async def macro_update(
        self,
        ctx: AppCtx,
        macro: str,
        parameters: str,
        character: str,
    ):
        """Update a macro using PARAMETER=VALUE pairs. Parameter names match macro creation."""
        await inconnu.macros.update(ctx, character, macro, parameters)

    @macro.command(name="delete")
    @option("macro", description="The macro to delete")
    @char_option("The character who owns the macro")
    async def macro_delete(
        self,
        ctx: AppCtx,
        macro: str,
        character: str,
    ):
        """Delete a macro."""
        await inconnu.macros.delete(ctx, character, macro)


def setup(bot: InconnuBot):
    """Add the cog to the bot."""
    bot.add_cog(Macros(bot))
