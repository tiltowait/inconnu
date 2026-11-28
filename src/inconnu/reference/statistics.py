"""reference/statistics.py - View character roll statistics"""

from collections import defaultdict
from datetime import UTC, datetime, timedelta

import discord
from beanie import PydanticObjectId

import constants
import db
import services
import ui
from ctx import AppCtx
from models import VChar
from services.haven import haven, player_lookup
from utils import get_avatar
from utils.urls import docs_url

__HELP_URL = docs_url("command-reference/miscellaneous#statistics")
DT_ST = "D"


async def statistics(
    ctx: AppCtx,
    character: str,
    style: str,
    date_rep: str | None,
    player: discord.Member | None,
    hidden: bool,
):
    """
    View the roll statistics for the user's characters.
    Args:
        trait (optional str): The trait to count
        date_rep (optional str): The YYYYMMDD date from which to look. Without
            it, every roll counts

    If trait is not provided, the bot will simply tally all roll results
    across all characters for the given time period. If it's provided, however,
    the bot will count all successes and number of rolls for the indicated trait
    across all of the user's characters on the server.
    """
    try:
        date = datetime.strptime(date_rep, "%Y%m%d") if date_rep is not None else None
    except ValueError:
        await ui.embeds.error(ctx, f"`{date_rep}` is not a valid date.")
        return

    try:
        owner = await player_lookup(ctx, player, False)

        # As Inconnu was originally made for Cape Town by Night, we will use
        # that server's weekly reset time as the cutoff--but only if we aren't
        # looking at the current date
        if date is not None and date.date() != datetime.now(UTC).date():
            date += timedelta(hours=19)

        if date is not None and date > datetime.now(UTC).replace(tzinfo=None):
            # Can't get stats from the future
            date_fmt = discord.utils.format_dt(date, DT_ST)
            await ctx.respond(f"{date_fmt} is in the future!", ephemeral=True)
            return

        if style == "General":
            await __general_statistics(ctx, date, owner, hidden)
        else:
            await __traits_statistics(ctx, character, date, hidden, player=owner)

    except LookupError as err:
        await ui.embeds.error(ctx, err, help=__HELP_URL)


def trait_successes_pipeline(charid: PydanticObjectId | None, date: datetime | None) -> list[dict]:
    """An aggregation pipeline totaling the successes of each pool operand in
    a character's rolls since a date (or ever, without one). Each result is
    {_id: operand, successes: total}.

    Stored pools look like "Strength + Animal Ken (Big Cats) - 1". Names have
    spaces, so we split on the operators, then drop any specialties.
    Subtracted traits aren't counted: we keep only what comes before a " - ",
    and a leading one keeps its minus sign ("-Strength")."""
    return [
        {
            "$match": {
                "charid": charid,
                "use_in_stats": True,
                "pool": {"$ne": None},
                **({"date": {"$gte": date}} if date is not None else {}),
            }
        },
        {
            "$project": {
                "pool": {"$split": ["$pool", " + "]},
                "successes": {
                    "$add": [
                        {"$cond": [{"$ne": ["$reroll", None]}, "$reroll.margin", "$margin"]},
                        "$difficulty",
                    ]
                },
            }
        },
        {"$unwind": "$pool"},
        {"$project": {"pool": {"$arrayElemAt": [{"$split": ["$pool", " - "]}, 0]}, "successes": 1}},
        {"$project": {"pool": {"$arrayElemAt": [{"$split": ["$pool", " ("]}, 0]}, "successes": 1}},
        {"$group": {"_id": "$pool", "successes": {"$sum": "$successes"}}},
    ]


@haven(__HELP_URL)
async def __traits_statistics(
    ctx: AppCtx,
    character: VChar,
    date: datetime | None,
    hidden: bool,
    *,
    player: discord.Member,
):
    """View the statistics for all traits since a given date."""
    pipeline = trait_successes_pipeline(character.id, date)
    async with await db.rolls.aggregate(pipeline) as cursor:
        successes = {doc["_id"]: doc["successes"] async for doc in cursor}

    if successes:
        stats = {}

        for trait in character.traits:
            # The successes include numbers, as well as traits the
            # character no longer has, so we get only the traits the
            # character actually has. If there aren't any successes, we
            # store a 0, because that is useful information, too.
            stats[trait.name] = successes.get(trait.name, 0)

        await __display_trait_statistics(ctx, character, stats, date, player, hidden)
    else:
        if date is None:
            # Lifetime rolls
            await ctx.respond(
                f"**{character.name}** has never made any trait rolls.", ephemeral=hidden
            )
        else:
            # Rolls since a given date
            date_fmt = discord.utils.format_dt(date, DT_ST)
            await ctx.respond(
                f"**{character.name}** hasn't made any trait rolls since {date_fmt}.",
                ephemeral=hidden,
            )


async def __display_trait_statistics(
    ctx: AppCtx,
    character: VChar,
    stats: dict[str, int],
    date: datetime | None,
    owner: discord.Member,
    hidden: bool,
):
    """Display the character traits in a paginated embed."""
    if date is None:
        title = f"{character.name}: Trait successes (Lifetime)"
    else:
        title = f"{character.name}: Trait successes since {discord.utils.format_dt(date, DT_ST)}"

    embed = discord.Embed(title=title)
    embed.set_author(name=owner.display_name, icon_url=get_avatar(owner))

    for group, subgroups in constants.GROUPED_TRAITS.items():
        embed.add_field(name="\u200b", value=f"**{group}**", inline=False)
        for subgroup, traits in subgroups.items():
            trait_list = []
            for trait in traits:
                successes = stats.pop(trait, 0)
                trait_list.append(f"***{trait}***: `{successes}`")

            embed.add_field(name=subgroup, value="\n".join(trait_list), inline=True)

    # User-defined traits
    if stats:
        traits = [f"***{trait}:*** `{successes}`" for trait, successes in stats.items()]
        traits = "\n".join(traits)
        embed.add_field(name="\u200b", value=f"**USER-DEFINED**\n{traits}", inline=False)

    footer = "The numbers represent the successes rolled for each trait during the time "
    footer += "period. All traits used in a roll are incremented equally by the number "
    footer += "of successes gained."
    embed.set_footer(text=footer)

    await ctx.respond(embed=embed, ephemeral=hidden)


async def __general_statistics(
    ctx: AppCtx, date: datetime | None, owner: discord.Member, hidden: bool
):
    """View the roll statistics for the user's characters."""
    col = db.characters
    pipeline = [
        {
            "$match": {
                "guild": ctx.guild_id,
                "user": owner.id,
            }
        },
        {
            "$lookup": {
                "from": "rolls",
                "localField": "_id",
                "foreignField": "charid",
                "as": "rolls",
            }
        },
        {"$unwind": "$rolls"},
        {
            "$match": {
                "rolls.use_in_stats": True,
                **({"rolls.date": {"$gte": date}} if date is not None else {}),
            }
        },
        {
            "$project": {
                "_id": 1,
                "name": 1,
                "rerolled": {"$cond": [{"$ne": ["$rolls.reroll", None]}, 1, 0]},
                "outcome": {
                    "$cond": [
                        {"$ne": ["$rolls.reroll", None]},
                        "$rolls.reroll.outcome",
                        "$rolls.outcome",
                    ]
                },
            }
        },
        {
            "$group": {
                "_id": {"charid": "$_id", "character": "$name", "outcome": "$outcome"},
                "outcome": {"$addToSet": "$outcome"},
                "rerolls": {"$sum": "$rerolled"},
                "count": {"$sum": 1},
            }
        },
        {
            "$group": {
                "_id": {"charid": "$_id.charid", "character": "$_id.character"},
                "rerolls": {"$sum": "$rerolls"},
                "outcomes": {"$push": {"k": {"$first": "$outcome"}, "v": "$count"}},
            }
        },
        {
            "$project": {
                "_id": "$_id.charid",
                "name": "$$ROOT._id.character",
                "rerolls": "$rerolls",
                "outcomes": {"$arrayToObject": "$outcomes"},
            }
        },
        {"$sort": {"name": 1}},
    ]
    async with await col.aggregate(pipeline) as cursor:
        results = await cursor.to_list(length=None)

    if not results:
        if ctx.user == owner:
            await ctx.respond("You haven't made any rolls on any characters.", ephemeral=True)
        else:
            await ctx.respond(
                f"{owner.display_name} hasn't made any rolls on any characters.", ephemeral=True
            )
        return

    if await services.settings.accessible(ctx):
        await __display_text(ctx, results, date, hidden)
    else:
        await __display_embed(ctx, results, date, owner, hidden)


async def __display_text(ctx: AppCtx, results: list[dict], date: datetime | None, hidden: bool):
    """Display the results using plain text."""
    if date is None:
        fmt_date = "(Lifetime)"
    else:
        fmt_date = "Since " + discord.utils.format_dt(date, DT_ST)

    msg = f"**Roll Statistics {fmt_date}**\n"
    for character in results:
        lines = [f"***{character['name']}***"]
        outcomes = defaultdict(int)
        outcomes.update(character["outcomes"])

        lines.append(f"Criticals: `{outcomes['critical']}`")
        lines.append(f"Successes: `{outcomes['success']}`")
        lines.append(f"Messies: `{outcomes['messy']}`")
        lines.append(f"Failures: `{outcomes['fail']}`")
        lines.append(f"Total Failures: `{outcomes['total_fail']}`")
        lines.append(f"Bestial Failures: `{outcomes['bestial']}`")
        lines.append(f"Rerolls: `{character['rerolls']}`")

        msg += "\n" + "\n".join(lines)

    await ctx.respond(msg, ephemeral=hidden)


async def __display_embed(
    ctx: AppCtx,
    results: list[dict],
    date: datetime | None,
    owner: discord.Member,
    hidden: bool,
):
    """Display the statistics in an embed."""
    if date is None:
        fmt_date = "(Lifetime)"
    else:
        fmt_date = "Since " + discord.utils.format_dt(date, DT_ST)

    embed = discord.Embed(title=f"Roll Statistics {fmt_date}")
    embed.set_author(name=owner.display_name, icon_url=get_avatar(owner))

    for character in results:
        outcomes = defaultdict(int)
        outcomes.update(character["outcomes"])

        lines = []
        lines.append(f"Criticals: `{outcomes['critical']}`")
        lines.append(f"Successes: `{outcomes['success']}`")
        lines.append(f"Messies: `{outcomes['messy']}`")
        lines.append(f"Failures: `{outcomes['fail']}`")
        lines.append(f"Total Failures: `{outcomes['total_fail']}`")
        lines.append(f"Bestial Failures: `{outcomes['bestial']}`")
        lines.append(f"Rerolls: `{character['rerolls']}`")

        embed.add_field(name=character["name"], value="\n".join(lines))

    await ctx.respond(embed=embed, ephemeral=hidden)
