"""interface/reference.py - A cog for reference material."""

from typing import TYPE_CHECKING

import discord
from discord import option
from discord.commands import OptionChoice, slash_command
from discord.ext import commands
from loguru import logger

import inconnu
import ui
from ctx import AppCtx
from inconnu.options import char_option, impairment_option, player_option
from interface import CommandCog
from models import ImpairmentCategory
from utils import decorators
from utils.discord_helpers import raw_bulk_delete_handler, raw_message_delete_handler
from utils.urls import docs_url

if TYPE_CHECKING:
    from bot import InconnuBot


class ReferenceCommands(CommandCog, name="Reference"):  # pyright: ignore[reportCallIssue, reportGeneralTypeIssues]
    """Look up rules, roll probabilities, and statistics."""

    docs = {
        "Miscellaneous": docs_url("command-reference/miscellaneous"),
        "Gameplay Shortcuts": docs_url("guides/gameplay-shortcuts"),
    }

    def __init__(self, bot: InconnuBot):
        super().__init__()
        self.bot = bot

    @slash_command()
    @option(
        "rating",
        description="The Blood Potency rating",
        choices=inconnu.options.ratings(1, 10),
    )
    async def bp(
        self,
        ctx: AppCtx,
        rating: int,
    ):
        """Look up Blood Potency effects."""
        await inconnu.reference.blood_potency(ctx, rating)

    @slash_command()
    @option("damage", description="The total Aggravated damage sustained", min_value=1)
    async def cripple(
        self,
        ctx: AppCtx,
        damage: int,
    ):
        """Generate a random crippling injury based on Aggravated damage."""
        await inconnu.reference.cripple(ctx, damage)

    @slash_command()
    @option("roll", description="The pool, hunger, and difficulty")
    @option(
        "reroll",
        description="The re-roll strategy to use",
        choices=[
            OptionChoice("Re-Roll Failures", "reroll_failures"),
            OptionChoice("Maximize Crits", "maximize_criticals"),
            OptionChoice("Avoid Messy", "avoid_messy"),
            OptionChoice("Risky Avoid Messy", "risky"),
        ],
        required=False,
    )
    @char_option("The character (if using traits)")
    @impairment_option()
    async def probability(
        self,
        ctx: AppCtx,
        roll: str,
        reroll: str,
        character: str,
        impairment_category: str | None,
    ):
        """Calculate outcome probabilities for a given roll."""
        await inconnu.reference.probability(
            ctx,
            roll,
            reroll,
            character,
            impairment_category=ImpairmentCategory.from_option(impairment_category),
        )

    @slash_command()
    @option(
        "minimum",
        description="The minimum Temperament",
        choices=(
            OptionChoice("Negligible", 1),
            OptionChoice("Fleeting", 6),
            OptionChoice("Intense", 9),
        ),
        default=1,
    )
    async def resonance(self, ctx: AppCtx, minimum: int):
        """Generate a random Resonance."""
        await inconnu.reference.resonance(ctx, minimum)

    @slash_command(contexts={discord.InteractionContextType.guild})
    @option(
        "style",
        description="Whether to display general success rates or trait successes",
        choices=["Traits", "General"],
    )
    @option("date", description="(Optional) YYYYMMDD date to count from", required=False)
    @char_option("The character whose statistics will be looked up")
    @player_option()
    @option("hidden", description="Whether to hide the results (default true)", default=True)
    async def statistics(
        self,
        ctx: AppCtx,
        style: str,
        date: str | None,
        character: str,
        player: discord.Member,
        hidden: bool,
    ):
        """View roll statistics for your characters."""
        await inconnu.reference.statistics(ctx, character, style, date, player, hidden)

    @slash_command()
    @option(
        "resonance",
        description="The resonance being rolled",
        choices=inconnu.reference.STANDARD_RESONANCES,
    )
    async def temperament(
        self,
        ctx: AppCtx,
        resonance: str,
    ):
        """Get a random temperament."""
        await inconnu.reference.random_temperament(ctx, resonance)

    # Roll statistics

    @commands.message_command(
        name="Toggle Roll Statistics",
        contexts={discord.InteractionContextType.guild},
    )
    @decorators.storyteller()
    async def toggle_roll_statistics(self, ctx: AppCtx, message: discord.Message):
        """Toggle whether a roll should be counted for statistical purposes."""
        if ctx.bot.user != message.author:
            await ctx.respond("This isn't an Inconnu roll message.", ephemeral=True)
            return

        toggled = await inconnu.stats.toggle_roll_stats(message.id)
        if toggled is None:
            await ctx.respond(
                "Unable to toggle stats. Either this isn't a roll, or it predates the feature.",
                ephemeral=True,
            )
        else:
            will_or_not = "will" if toggled else "will not"

            content = "" if toggled else "This roll **will not** be included in statistics."
            msg = f"[This roll]({message.jump_url}) **{will_or_not}** be included in statistics."
            embed = discord.Embed(description=msg)

            try:
                await message.edit(content=content)
                await ctx.respond(embed=embed, ephemeral=True)
            except discord.Forbidden:
                await ui.embeds.error(
                    ctx,
                    f"{ctx.bot.me.mention} needs the `View Messages` "
                    "permission to edit the message. If this is a thread, then "
                    "make sure it's unlocked.",
                    (" ", f"[Jump to message.]({message.jump_url})"),
                    footer="The roll statistics were still toggled! Running "
                    "the command again will undo what you just did.",
                    title="Roll stats toggled but unable to edit message",
                )

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        """Bulk remove rolls from statistics."""
        # We only need the message IDs
        deletions = raw_bulk_delete_handler(payload, self.bot, lambda id: id)
        if deletions:
            logger.debug("REFERENCE: Deleting {} potential roll records", len(deletions))
            await inconnu.stats.roll_message_deleted(*deletions)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, raw_message: discord.RawMessageDeleteEvent):
        """Remove the roll from statistics."""

        async def deletion_handler(message_id: int):
            """Handler that performs the actual database write."""
            logger.debug("REFERENCE: Deleting possible roll record")
            await inconnu.stats.roll_message_deleted(message_id)

        await raw_message_delete_handler(raw_message, self.bot, deletion_handler)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        """Mark all rolls in the deleted channel as deleted."""
        logger.info(
            "REFERENCE: Deleting all roll records in deleted channel {} ({})",
            channel.name,
            channel.id,
        )
        await inconnu.stats.delete_rolls_in_channel(channel)


def setup(bot: InconnuBot):
    """Add the cog to the bot."""
    bot.add_cog(ReferenceCommands(bot))
