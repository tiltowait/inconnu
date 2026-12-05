"""A tool for substituting `/command` text into command mentions."""

import re
from typing import TYPE_CHECKING, Any

import discord
from loguru import logger

from constants import MAX_EMBED_DESCRIPTION_LENGTH, MAX_EMBED_FIELD_LENGTH
from ctx import AppInvocation

if TYPE_CHECKING:
    from bot import InconnuBot


def mention_commands(bot: InconnuBot, text: str | None) -> str | None:
    """Substitute `/command` strings in the text for command mentions."""
    if text:
        for cmd_str in set(re.findall(r"`/[A-Za-z]+[A-Za-z_\s]*`", text)):
            if mention := bot.cmd_mention(cmd_str[2:-1]):
                text = text.replace(cmd_str, mention)
                logger.debug("Replaced {} with {}", cmd_str, mention)

    return text


def _mention_within(bot: InconnuBot, text: str | None, limit: int) -> str | None:
    """Substitute command mentions unless they'd push the text past the limit.
    Mentions are longer than the commands, and clipping could cut one in half,
    so text that wouldn't fit keeps its plain commands."""
    mentioned = mention_commands(bot, text)
    if mentioned is not None and len(mentioned) > limit:
        return text
    return mentioned


def mention_embed_commands(bot: InconnuBot, embed: discord.Embed):
    """Substitute `/command` strings in the embed's description and field values."""
    embed.description = _mention_within(bot, embed.description, MAX_EMBED_DESCRIPTION_LENGTH)
    for field in embed.fields:
        field.value = _mention_within(bot, field.value, MAX_EMBED_FIELD_LENGTH) or ""


async def cmd_replace_respond(
    ctx: AppInvocation, content: str | None = None, **kwargs: Any
) -> discord.Interaction | discord.WebhookMessage:
    """Substitute command names for command mentions and respond."""
    content = mention_commands(ctx.client, content)

    if (embed := kwargs.get("embed")) is not None:
        mention_embed_commands(ctx.client, embed)

    return await ctx.respond(content, **kwargs)
