"""Tests for loading the Markdown docs."""

import posixpath
import re
from pathlib import Path

import pytest

from routes.docs import loader
from routes.docs.models import DocPage

# A link's target, with an optional title that may hold escaped quotes
LINK = re.compile(r'\]\(([^)\s]+)(?:\s+"(?:[^"\\]|\\.)*")?\)')

SUMMARY = """# Table of contents

* [Inconnu](README.md)
  * [Basic Features](inconnu/basic-features.md)
* [Discord FAQ](https://support.discord.com)

## Guides

* [Quickstart](guides/quickstart/README.md)
  * [Specialties](guides/quickstart/specialties.md)
    * [Deep](guides/quickstart/deep.md)
  * [Trackers](guides/quickstart/trackers.md)

***

* [Contact](contact.md)
"""

FILES = {
    "README.md",
    "inconnu/basic-features.md",
    "guides/quickstart/README.md",
    "guides/quickstart/specialties.md",
    "guides/quickstart/deep.md",
    "guides/quickstart/trackers.md",
    "contact.md",
}


def write_docs(directory: Path, pages: dict[str, str]):
    """Write a docs directory: the given pages, a SUMMARY linking each, and an asset."""
    for file, text in pages.items():
        path = directory / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    summary = "".join(f"* [{file}]({file})\n" for file in pages)
    (directory / "SUMMARY.md").write_text(summary)
    (directory / "assets").mkdir()
    (directory / "assets" / "image.png").write_bytes(b"png")


def test_real_docs_load():
    """The repo's docs parse, and every page has a title. Loading also checks
    that every sidebar link points to a page."""
    bundle = loader.load(loader.DOCS_DIR)

    assert bundle.pages
    assert all(page.title for page in bundle.pages)
    assert "SUMMARY.md" not in {page.file for page in bundle.pages}


@pytest.mark.parametrize(
    "file,expected",
    [
        ("README.md", ""),
        ("contact.md", "contact"),
        ("guides/quickstart/README.md", "guides/quickstart"),
        ("guides/quickstart/specialties.md", "guides/quickstart/specialties"),
    ],
)
def test_page_path(file: str, expected: str):
    """READMEs stand for their directory; other pages drop .md."""
    assert loader.page_path(file) == expected


@pytest.mark.parametrize(
    "markdown,expected",
    [
        ("# 🥇 Specialties", {"-specialties"}),  # The space after the emoji remains
        ("### You aren't able to upload images", {"you-arent-able-to-upload-images"}),
        ("### `experience_permissions`", {"experience_permissions"}),
        ("### Use emojis (server)", {"use-emojis-server"}),
        ("## Notes\n## Notes\n## Notes", {"notes", "notes-1", "notes-2"}),
        ("```\n# comment\n```\n## Real", {"real"}),
        ("```command\n/macro create\n```\n```\n/vr\n```", {"macro-create"}),
        ("## /vr\n```command\nvr\n```", {"vr", "vr-1"}),
    ],
)
def test_heading_anchors(markdown: str, expected: set[str]):
    """Anchors follow GitHub's rules, and code blocks aren't headings. Command
    blocks' commands are anchors, as their cards are."""
    assert loader.heading_anchors(markdown) == expected


@pytest.mark.parametrize(
    "markdown,expected",
    [
        ("```command\n/character display\n```", ["character display"]),
        ("```command\ncharacter   display\n```", ["character display"]),
        ("```command\n/character\n  display\n```", ["character display"]),
        ("```\n/vr\n```\n## /roll", []),
        ("```command\n/vr\n```\n```command\n/roll\n```", ["vr", "roll"]),
    ],
)
def test_command_blocks(markdown: str, expected: list[str]):
    """A block is one name, slash optional, whitespace collapsed, as the app
    reads it. Plain code blocks and headings aren't command blocks."""
    assert loader.command_blocks(markdown) == expected


def test_parse_page_frontmatter():
    """Frontmatter supplies the description and is removed from the Markdown."""
    text = "---\ndescription: >-\n  Folded\n  text.\n---\n\n# 💡 Title\n\nBody\n"
    page = loader.parse_page("guides/basics.md", text)

    assert page.path == "guides/basics"
    assert page.file == "guides/basics.md"
    assert page.title == "💡 Title"
    assert page.description == "Folded text."
    assert page.markdown == "# 💡 Title\n\nBody\n"


def test_parse_page_without_frontmatter():
    """Pages without frontmatter have no description."""
    page = loader.parse_page("contact.md", "# Contact\n\nBody\n")

    assert page.description is None
    assert page.markdown == "# Contact\n\nBody\n"


def test_parse_page_ignores_code_headings():
    """A "# " line in a code block isn't the title."""
    text = "Intro\n\n```\n# comment\n```\n\n# Real title\n"
    assert loader.parse_page("page.md", text).title == "Real title"


def test_parse_page_requires_title():
    """A page without an H1 is an error."""
    with pytest.raises(ValueError, match="page.md has no title"):
        loader.parse_page("page.md", "## Not a title\n")


def test_parse_summary_sections():
    """Headings start titled sections, and *** starts an untitled one. Items
    before any heading go in an untitled section."""
    sections = loader.parse_summary(SUMMARY, FILES)

    assert [section.title for section in sections] == [None, "Guides", None]
    assert [item.title for item in sections[2].items] == ["Contact"]


def test_parse_summary_links():
    """Docs links become page paths; external links stay URLs."""
    sections = loader.parse_summary(SUMMARY, FILES)
    home, faq = sections[0].items

    assert home.path == ""
    assert home.url is None
    assert faq.path is None
    assert faq.url == "https://support.discord.com"


def test_parse_summary_nesting():
    """Entries nest by two spaces, and a shallower entry returns to its level."""
    quickstart = loader.parse_summary(SUMMARY, FILES)[1].items[0]

    assert quickstart.path == "guides/quickstart"
    assert [child.title for child in quickstart.children] == ["Specialties", "Trackers"]
    assert [child.title for child in quickstart.children[0].children] == ["Deep"]


def test_parse_summary_missing_page():
    """A sidebar link to a page that doesn't exist is an error."""
    with pytest.raises(ValueError, match="missing page: contact.md"):
        loader.parse_summary(SUMMARY, FILES - {"contact.md"})


def test_load(tmp_path: Path):
    """Loading reads every page except SUMMARY.md, with the sidebar."""
    write_docs(tmp_path, {"README.md": "# Home\n", "guides/a.md": "# A\n"})
    bundle = loader.load(tmp_path)

    assert [page.file for page in bundle.pages] == ["README.md", "guides/a.md"]
    assert [item.path for item in bundle.nav[0].items] == ["", "guides/a"]


def test_load_version_tracks_content(tmp_path: Path):
    """The version is stable for the same docs and changes when a page does."""
    write_docs(tmp_path, {"README.md": "# Home\n"})
    first = loader.load(tmp_path).version

    assert loader.load(tmp_path).version == first

    (tmp_path / "README.md").write_text("# Home\n\nNew text\n")
    assert loader.load(tmp_path).version != first


def test_assets(tmp_path: Path):
    """Assets are listed by name."""
    write_docs(tmp_path, {"README.md": "# Home\n"})
    assert loader.assets(tmp_path) == {"image.png": tmp_path / "assets" / "image.png"}


def test_assets_skip_dotfiles(tmp_path: Path):
    """Dotfiles, like Finder's .DS_Store, aren't assets."""
    write_docs(tmp_path, {"README.md": "# Home\n"})
    (tmp_path / "assets" / ".DS_Store").write_bytes(b"")
    assert loader.assets(tmp_path) == {"image.png": tmp_path / "assets" / "image.png"}


def redirect_pages() -> list[DocPage]:
    """Pages for redirect tests: a macro reference with a heading per command."""
    return [
        loader.parse_page("command-reference/macros.md", "# Macros\n\n## /macro create\n"),
        loader.parse_page("README.md", "# Home\n"),
    ]


def test_parse_redirects():
    """Redirects map old paths to new paths, with or without anchors."""
    text = (
        "# A comment\n"
        "command-reference/macros/creation: command-reference/macros#macro-create\n"
        "old/home: ''\n"
    )
    assert loader.parse_redirects(text, redirect_pages()) == {
        "command-reference/macros/creation": "command-reference/macros#macro-create",
        "old/home": "",
    }


@pytest.mark.parametrize(
    "text,error",
    [
        ("command-reference/macros: README", "redirects a live page: command-reference/macros"),
        ("old: command-reference/gone", "redirects old to a missing page: command-reference/gone"),
        ("old: command-reference/macros#macro-gone", "missing heading: command-reference/macros#"),
    ],
)
def test_parse_redirects_invalid(text: str, error: str):
    """Redirecting a live page, or to a missing page or heading, is an error."""
    with pytest.raises(ValueError, match=error):
        loader.parse_redirects(text, redirect_pages())


def test_load_redirects(tmp_path: Path):
    """Redirects are loaded when redirects.yml exists, and change the version."""
    write_docs(tmp_path, {"README.md": "# Home\n"})
    bundle = loader.load(tmp_path)
    assert bundle.redirects == {}

    (tmp_path / "redirects.yml").write_text("old: ''\n")
    redirected = loader.load(tmp_path)

    assert redirected.redirects == {"old": ""}
    assert redirected.version != bundle.version


def broken_links(pages: list[DocPage], directory: Path) -> list[str]:
    """Each relative link, outside of code blocks, whose page, asset, or heading
    doesn't exist, as "file: link"."""
    by_file = {page.file: page for page in pages}
    broken = []
    for page in pages:
        in_code = False
        for line in page.markdown.splitlines():
            if line.startswith("```"):
                in_code = not in_code
            if in_code:
                continue
            for link in LINK.findall(line):
                if link.startswith(("http://", "https://", "mailto:")):
                    continue
                target, _, anchor = link.partition("#")
                if target:
                    file = posixpath.normpath(posixpath.join(posixpath.dirname(page.file), target))
                else:
                    file = page.file
                if file in by_file:
                    if anchor and anchor not in loader.heading_anchors(by_file[file].markdown):
                        broken.append(f"{page.file}: {link}")
                elif not (directory / file).is_file():
                    broken.append(f"{page.file}: {link}")
    return broken


def test_real_docs_links():
    """Every relative link in the repo's docs points to a page, a heading on
    one, or an asset."""
    bundle = loader.load(loader.DOCS_DIR)
    assert broken_links(bundle.pages, loader.DOCS_DIR) == []


def linked_assets(pages: list[DocPage]) -> set[str]:
    """The names of the assets the pages link to, outside of code blocks."""
    linked = set()
    for page in pages:
        in_code = False
        for line in page.markdown.splitlines():
            if line.startswith("```"):
                in_code = not in_code
            if in_code:
                continue
            for link in LINK.findall(line):
                target = link.partition("#")[0]
                file = posixpath.normpath(posixpath.join(posixpath.dirname(page.file), target))
                if file.startswith("assets/"):
                    linked.add(posixpath.basename(file))
    return linked


def test_real_docs_assets_used():
    """Every asset is used by some page, so stale images don't pile up."""
    bundle = loader.load(loader.DOCS_DIR)
    unused = set(loader.assets(loader.DOCS_DIR)) - linked_assets(bundle.pages)
    assert not unused


def test_linked_assets(tmp_path: Path):
    """Asset links count relative to the linking page, even with escaped quotes
    in their titles; links in code blocks and to pages don't."""
    write_docs(
        tmp_path,
        {
            "README.md": "# Home\n\n![a](assets/image.png)\n",
            "guides/page.md": (
                '# Page\n\n![b](../assets/other.webp "A \\"quoted\\" title") [home](../README.md)\n'
                "```\n![skipped](../assets/code.png)\n```\n"
            ),
        },
    )
    assert linked_assets(loader.load(tmp_path).pages) == {"image.png", "other.webp"}


def test_broken_links(tmp_path: Path):
    """Missing pages, headings, and assets are caught, relative to the linking
    page; links in code blocks and external links are skipped."""
    write_docs(
        tmp_path,
        {
            "README.md": "# Home\n\n## Setup\n",
            "guides/page.md": (
                "# Page\n\n"
                '[ok](../README.md#setup) [ok](#page) ![ok](../assets/image.png "Title")\n'
                "[ok](https://example.com/missing.md)\n"
                "[bad](README.md) [bad](../README.md#nope) [bad](#nope)\n"
                "![bad](../assets/missing.png)\n"
                "```\n[skipped](missing.md)\n```\n"
            ),
        },
    )
    bundle = loader.load(tmp_path)

    assert broken_links(bundle.pages, tmp_path) == [
        "guides/page.md: README.md",
        "guides/page.md: ../README.md#nope",
        "guides/page.md: #nope",
        "guides/page.md: ../assets/missing.png",
    ]
