"""Exporting the bot's slash commands for the docs."""

from collections.abc import Iterable
from typing import cast

from discord import ApplicationCommand, SlashCommand, SlashCommandGroup
from pydantic import JsonValue

type CommandDict = dict[str, JsonValue]


def with_defaults(command: SlashCommand | SlashCommandGroup) -> CommandDict:
    """The command's dict, as py-cord sends it to Discord, with each option's
    default added. Discord doesn't take defaults, so py-cord leaves them out."""
    as_dict: CommandDict = command.to_dict()
    if isinstance(command, SlashCommandGroup):
        subcommands: list[JsonValue] = [with_defaults(sub) for sub in command.subcommands]
        as_dict["options"] = subcommands
    else:
        options = cast(list[CommandDict], as_dict["options"])
        for option, option_dict in zip(command.options, options, strict=True):
            option_dict["default"] = option.default
    return as_dict


def export(commands: Iterable[ApplicationCommand]) -> list[CommandDict]:
    """The slash commands' dicts, by name. Commands with default member
    permissions (the admin commands) are hidden from members, so they're left
    out."""
    slash = (
        c
        for c in commands
        if isinstance(c, SlashCommand | SlashCommandGroup) and c.default_member_permissions is None
    )
    return [with_defaults(c) for c in sorted(slash, key=lambda c: c.name)]
