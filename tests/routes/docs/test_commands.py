"""Tests for exporting the slash commands for the docs."""

from collections.abc import Iterator
from typing import cast

import discord
import pytest

from bot import InconnuBot
from routes.docs import commands
from routes.docs.commands import CommandDict
from routes.docs.models import DocsBundle

type JsonDicts = list[CommandDict]


@pytest.fixture(scope="module")
def exported() -> Iterator[JsonDicts]:
    """The real bot's exported commands."""
    bot = InconnuBot(intents=discord.Intents.none())
    yield commands.export(bot.pending_application_commands)


def find(dicts: JsonDicts, *path: str) -> CommandDict:
    """The command, subcommand, or option at the path of names."""
    found = next(d for d in dicts if d["name"] == path[0])
    if len(path) == 1:
        return found
    return find(cast(JsonDicts, found["options"]), *path[1:])


def test_sorted_by_name(exported: JsonDicts):
    """Commands are sorted by name."""
    names = [str(d["name"]) for d in exported]
    assert names == sorted(names)


def test_admin_commands_excluded(exported: JsonDicts):
    """Commands with default member permissions are left out."""
    names = [str(d["name"]) for d in exported]
    assert "lockdown" not in names
    assert "vr" in names


def test_defaults_injected(exported: JsonDicts):
    """Options carry their defaults alongside their choices."""
    count = find(exported, "rouse", "count")
    assert count["default"] == 1
    assert count["required"] is False
    assert count["choices"]

    assert find(exported, "remorse", "lasombra_alt")["default"] is False


def test_subgroup_defaults_injected(exported: JsonDicts):
    """Options in nested subcommands get defaults too."""
    remove = find(exported, "experience", "remove")
    subcommands = remove["options"]
    assert isinstance(subcommands, list) and subcommands
    for sub in subcommands:
        assert isinstance(sub, dict)
        options = sub["options"]
        assert isinstance(options, list)
        assert all(isinstance(o, dict) and "default" in o for o in options)


def test_bundle_accepts_export(exported: JsonDicts):
    """Every default is JSON, so the bundle validates."""
    bundle = DocsBundle(version="", nav=[], pages=[], commands=exported)
    assert bundle.model_dump_json()
