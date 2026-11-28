"""Tests for exporting the slash commands for the docs."""

import re
from collections.abc import Iterator
from typing import cast

import discord
import pytest

from bot import InconnuBot
from routes.docs import commands, loader
from routes.docs.commands import CommandDict
from routes.docs.models import DocsBundle

# A fence opening or closing a code block, possibly in a callout ("> ```")
FENCE = re.compile(r"^(?:\s*>)*\s*```(\S*)\s*$")

# Option types for subcommands and subcommand groups
SUBCOMMAND_TYPES = {1, 2}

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


def documented_commands() -> list[tuple[str, str]]:
    """Each command named in the docs' ```command blocks, as (file, name)."""
    return [
        (page.file, name)
        for page in loader.load(loader.DOCS_DIR).pages
        for name in loader.command_blocks(page.markdown)
    ]


def leaf_commands(dicts: JsonDicts, prefix="") -> set[str]:
    """The qualified names of the commands that run: no groups."""
    names = set()
    for d in dicts:
        name = f"{prefix}{d['name']}"
        subs = [o for o in cast(JsonDicts, d["options"]) if o.get("type") in SUBCOMMAND_TYPES]
        names |= leaf_commands(subs, f"{name} ") if subs else {name}
    return names


def runnable_options(dicts: JsonDicts, prefix="") -> dict[str, list[str]]:
    """The option names of each command that runs, by qualified name."""
    found = {}
    for d in dicts:
        name = f"{prefix}{d['name']}"
        options = cast(JsonDicts, d["options"])
        subs = [o for o in options if o.get("type") in SUBCOMMAND_TYPES]
        if subs:
            found |= runnable_options(subs, f"{name} ")
        else:
            found[name] = [str(o["name"]) for o in options]
    return found


def example_blocks() -> list[tuple[str, str]]:
    """Each ```example block in the docs, callouts included, as (file, text)."""
    found = []
    for page in loader.load(loader.DOCS_DIR).pages:
        block: list[str] | None = None
        for line in page.markdown.splitlines():
            if match := FENCE.match(line):
                if block is not None:
                    found.append((page.file, "\n".join(block)))
                    block = None
                elif match.group(1) == "example":
                    block = []
            elif block is not None:
                block.append(re.sub(r"^(?:\s*>)*\s?", "", line))
    return found


def parses_as_example(text: str, commands: dict[str, list[str]]) -> bool:
    """Whether inconnu-app reads the example block as commands: one per line,
    blank lines skipped, each read by parses_as_command(). If any line isn't
    one, the app shows the whole block as plain code."""
    lines = [line for line in text.splitlines() if line.strip()]
    return bool(lines) and all(parses_as_command(line, commands) for line in lines)


def parses_as_command(line: str, commands: dict[str, list[str]]) -> bool:
    """Whether inconnu-app's parseExample() reads the line: a command that runs
    (the longest name it starts with, up to three words), then only that
    command's option:value pairs."""
    line = " ".join(line.split())
    if not line.startswith("/"):
        return False

    words = line[1:].split(" ")
    for n in range(min(len(words), 3), 0, -1):
        if (options := commands.get(" ".join(words[:n]))) is not None:
            rest = " ".join(words[n:])
            break
    else:
        return False

    if not rest:
        return True
    if not options:
        return False
    names = "|".join(re.escape(o) for o in options)
    return re.split(rf"(?:^| )({names}):", rest)[0] == ""


@pytest.mark.parametrize(
    "text,expected",
    [
        ("/vr syntax:str+brawl hunger 3", True),
        ("/character wizard", True),
        ("/traits rename trait:Night Driving new_name:Getaway Driving", True),
        ("/macro create name:<name> pool:<pool>", True),
        ("/vr str+brawl", False),  # Text before the first option
        ("/vr sintax:str+brawl", False),  # Not an option
        ("/coinflip heads", False),  # No options to take
        ("/macro", False),  # A group
        ("vr syntax:3", False),  # No slash
        ("/vr syntax:3\n\n/character wizard", True),  # One command per line
        ("/vr syntax:3\nthen roll again", False),  # A line that isn't a command
        ("\n", False),  # Nothing
    ],
)
def test_parses_as_example(exported: JsonDicts, text: str, expected: bool):
    """Examples parse as the app parses them."""
    assert parses_as_example(text, runnable_options(exported)) == expected


def test_docs_examples(exported: JsonDicts):
    """Every ```example block parses, so the app shows it as a command."""
    commands = runnable_options(exported)
    examples = example_blocks()
    assert examples
    bad = [f"{file}: {text}" for file, text in examples if not parses_as_example(text, commands)]
    assert not bad


def test_leaf_commands(exported: JsonDicts):
    """Leaves are commands that run, not their groups."""
    leaves = leaf_commands(exported)
    assert {"vr", "experience award", "character image upload"} <= leaves
    assert not {"experience", "character image"} & leaves


def test_docs_command_blocks(exported: JsonDicts):
    """Every ```command block names a command that runs, not a group, since the
    app only makes cards (and their anchors) for those."""
    leaves = leaf_commands(exported)
    unknown = [f"{file}: /{name}" for file, name in documented_commands() if name not in leaves]
    assert not unknown


def test_every_command_documented(exported: JsonDicts):
    """Every command but the admin commands has a ```command block."""
    documented = {name for _, name in documented_commands()}
    missing = sorted(leaf_commands(exported) - documented)
    assert not missing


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
