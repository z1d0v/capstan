#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Shipped theme manifests name no device maker or device: the [theme] description and every comment of each
packaged theme.toml (and capstan-ui's bundled Modern fallback) are free of "Sony" and "Walkman",
and so is every comment in every other text file of each theme package (Lua, Python generators, TOML, INI, conf,
SVG/XML, shell, PKGBUILD), the theme engine package capstan-theme included. LICENSE files are
excluded: their trademark notes name the maker on purpose. docs/THEMES.md (shipped by capstan-theme) names neither
outside its trademark note (the bullet that points to docs/TRADEMARKS.md).
Reads the source tree, so it runs without staged themes."""
from __future__ import annotations

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANNED = re.compile(r"sony|walkman", re.I)


def manifests() -> list[Path]:
    found = sorted(ROOT.glob("packages/capstan-theme-*/theme/theme.toml"))
    found += sorted(ROOT.glob("packages/capstan-theme-*/files/theme.toml"))
    found.append(ROOT / "ui/capstan-ui/capstan_ui/theme_default/theme.toml")
    return [p for p in found if p.is_file()]


def comments(text: str) -> list[tuple[int, str]]:
    """(line number, comment text) for every TOML comment, skipping '#' inside quoted strings."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        quote = None
        for i, ch in enumerate(line):
            if quote:
                if ch == "\\" and quote == '"':
                    continue
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "#":
                out.append((n, line[i + 1:]))
                break
    return out


# Line-comment markers by file kind; a file of unknown kind is checked for all of them.
HASH = ("#",)
LUA = ("--",)
XML = ("<!--",)
C = ("//", "/*")
MARKERS = {
    ".toml": HASH, ".ini": HASH, ".conf": HASH, ".theme": HASH, ".sh": HASH, ".py": HASH + LUA,
    ".lua": LUA, ".svg": XML, ".xml": XML, ".css": ("/*",), ".json": (), ".md": (), ".txt": (),
}
ALL = HASH + LUA + XML + C


def package_files() -> list[Path]:
    """Every text file in every capstan-theme-* package directory and the capstan-theme engine package, LICENSE files
    and __pycache__ excluded."""
    out = []
    paths = [*ROOT.glob("packages/capstan-theme-*/**/*"), *ROOT.glob("packages/capstan-theme/**/*")]
    for p in sorted(paths):
        if not p.is_file() or p.name.upper().startswith("LICENSE") or "__pycache__" in p.parts:
            continue
        try:
            p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        out.append(p)
    return out


def file_comments(p: Path, text: str) -> list[tuple[int, str]]:
    """(line number, comment text) for every comment in a theme package file.

    TOML uses the quote-aware scanner. Other kinds take the text after the first comment marker on a line; .py
    also takes '--' so Lua comments in generator templates (generated hyprland.lua) are checked. A '#' inside a
    string can read as a comment; that only matters if the rest of the line names the device, which is unwanted
    in a shipped file anyway. Block comments: a line inside '/* */' or '<!-- -->' counts as comment text."""
    if p.suffix == ".toml":
        return comments(text)
    markers = ALL if p.name == "PKGBUILD" or p.suffix not in MARKERS else MARKERS[p.suffix]
    if p.name == "PKGBUILD":
        markers = HASH
    out = []
    block_end = None
    for n, line in enumerate(text.splitlines(), 1):
        if block_end:
            out.append((n, line))
            if block_end in line:
                block_end = None
            continue
        hits = [(line.find(m), m) for m in markers if m in line]
        if not hits:
            continue
        i, m = min(hits)
        rest = line[i + len(m):]
        out.append((n, rest))
        end = {"<!--": "-->", "/*": "*/"}.get(m)
        if end and end not in rest:
            block_end = end
    return out


def guide_lines(text: str) -> list[tuple[int, str]]:
    """(line number, line) of a Markdown guide, without any list item or paragraph that cites docs/TRADEMARKS.md
    (the trademark notes, which name the maker on purpose). A block runs until a blank line or the next list item."""
    blocks: list[list[tuple[int, str]]] = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            blocks.append([])
            continue
        if not blocks or line.lstrip().startswith(("- ", "* ", "#", "|")):
            blocks.append([])
        blocks[-1].append((n, line))
    return [x for b in blocks if not any("TRADEMARKS.md" in ln for _, ln in b) for x in b]


class ThemeTextTest(unittest.TestCase):
    def test_found_the_manifests(self):
        names = {p.parts[-3] for p in manifests()}
        self.assertIn("capstan-theme-modern", names)
        self.assertGreaterEqual(len(manifests()), 6)

    def test_descriptions(self):
        for p in manifests():
            with self.subTest(theme=str(p.relative_to(ROOT))):
                desc = tomllib.loads(p.read_text(encoding="utf-8")).get("theme", {}).get("description", "")
                self.assertTrue(desc)
                self.assertIsNone(BANNED.search(desc), desc)

    def test_comments(self):
        for p in manifests():
            with self.subTest(theme=str(p.relative_to(ROOT))):
                bad = [(n, c.strip()) for n, c in comments(p.read_text(encoding="utf-8")) if BANNED.search(c)]
                self.assertEqual(bad, [])

    def test_package_file_comments(self):
        """Every comment in every shipped theme package file, not only theme.toml."""
        files = package_files()
        kinds = {p.suffix or p.name for p in files}
        self.assertIn(ROOT / "packages/capstan-theme/capstan-theme", files)
        self.assertTrue({".lua", ".py", ".toml", "PKGBUILD"} <= kinds, kinds)
        for p in files:
            with self.subTest(file=str(p.relative_to(ROOT))):
                text = p.read_text(encoding="utf-8")
                bad = [(n, c.strip()) for n, c in file_comments(p, text) if BANNED.search(c)]
                self.assertEqual(bad, [])

    def test_themes_guide(self):
        """docs/THEMES.md, shipped as /usr/share/capstan/THEMES.md: no device or maker name outside trademark notes."""
        bad = [(n, line.strip()) for n, line in guide_lines((ROOT / "docs/THEMES.md").read_text(encoding="utf-8"))
               if BANNED.search(line)]
        self.assertEqual(bad, [])

    def test_guide_scanner(self):
        text = "- The panel.\n- Uses Sony marks,\n  see `docs/TRADEMARKS.md`.\n- On the Walkman."
        self.assertEqual(guide_lines(text), [(1, "- The panel."), (4, "- On the Walkman.")])

    def test_license_files_skipped(self):
        names = {p.name for p in package_files()}
        self.assertFalse(any(n.upper().startswith("LICENSE") for n in names))

    def test_file_comment_scanner(self):
        self.assertEqual(file_comments(Path("x.lua"), 'a = 1 -- Walkman'), [(1, " Walkman")])
        self.assertEqual(file_comments(Path("g.py"), 'x = 1  # Sony\n    -- the Walkman panel'),
                         [(1, " Sony"), (2, " the Walkman panel")])
        self.assertEqual(file_comments(Path("a.svg"), '<svg>\n<!-- one\nSony\n-->\n</svg>'),
                         [(2, " one"), (3, "Sony"), (4, "-->")])
        self.assertEqual(file_comments(Path("PKGBUILD"), 'pkgrel=2 # Sony'), [(1, " Sony")])
        self.assertEqual(file_comments(Path("README.md"), '# Sony'), [])

    def test_ui_test_fixtures(self):
        """The UI tests' theme copies say the same (and Midnight Gold / Tokyo Night match their packages)."""
        fixtures = sorted(ROOT.glob("ui/tests/fixtures/themes/*/theme.toml"))
        self.assertTrue(fixtures)
        for p in fixtures:
            with self.subTest(fixture=p.parent.name):
                desc = tomllib.loads(p.read_text(encoding="utf-8")).get("theme", {}).get("description", "")
                self.assertIsNone(BANNED.search(desc), desc)
        for theme, src in (("midnight-gold", "packages/capstan-theme-midnight-gold/theme/theme.toml"),
                           ("tokyo-night", "packages/capstan-theme-tokyo-night/files/theme.toml")):
            want = tomllib.loads((ROOT / src).read_text(encoding="utf-8"))["theme"]["description"]
            got = tomllib.loads((ROOT / "ui/tests/fixtures/themes" / theme / "theme.toml").read_text(encoding="utf-8"))
            self.assertEqual(got["theme"]["description"], want, theme)

    def test_comment_scanner(self):
        self.assertEqual(comments('a = "x # not a comment" # Sony'), [(1, " Sony")])
        self.assertEqual(comments("# Walkman\nb = 1"), [(1, " Walkman")])


if __name__ == "__main__":
    unittest.main()
