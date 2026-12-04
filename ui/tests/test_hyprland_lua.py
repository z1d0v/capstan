"""Shipped Hyprland Lua must not block the compositor main loop."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SHIPPED_LUA = (
    ROOT / "capstan-player" / "hyprland" / "capstan-player.lua",
    ROOT / "capstan-player" / "hyprland" / "am2-player.lua",
    ROOT / "capstan-shell" / "hyprland" / "capstan-shell.lua",
)

SHIPPED_CONF = (
    ROOT / "capstan-shell" / "hyprland" / "capstan-shell.conf",
    ROOT / "capstan-widgets" / "hyprland" / "capstan-widgets.conf",
    ROOT / "capstan-player" / "hyprland" / "capstan-player.conf",
)

LAYER_NAMESPACES = (
    "capstan-osd",
    "capstan-bar",
    "capstan-shade",
    "capstan-power",
    "capstan-lock",
    "capstan-widgets",
)

# Tokens that deadlock Hyprland when used from a Lua callback on the main loop.
BLOCKING = ("os.execute", "io.popen")


def _strip_lua_comments(text: str) -> str:
    """Drop Lua line comments, keeping string literals intact."""
    out = []
    i = 0
    n = len(text)
    quote = None
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "-" and i + 1 < n and text[i + 1] == "-":
            # long comment --[[ ... ]] is not used in our shipped files
            while i < n and text[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _live_conf_lines(text: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


class HyprlandLuaTests(unittest.TestCase):
    def test_shipped_lua_files_exist(self):
        for path in SHIPPED_LUA:
            self.assertTrue(path.is_file(), f"missing shipped lua: {path}")

    def test_shipped_lua_has_no_os_execute_or_io_popen(self):
        for path in SHIPPED_LUA:
            code = _strip_lua_comments(path.read_text(encoding="utf-8"))
            for token in BLOCKING:
                self.assertNotIn(
                    token,
                    code,
                    f"{path.relative_to(ROOT)} contains blocking {token}",
                )

    def test_shipped_lua_has_no_blocking_hyprctl(self):
        # hyprctl is allowed only as the argument of async hl.exec_cmd /
        # hl.dsp.exec_cmd (not os.execute or a bare call).
        allowed = re.compile(
            r"""hl(?:\.dsp)?\.exec_cmd\(\s*(["']).*\bhyprctl\b.*\1\s*\)"""
        )
        for path in SHIPPED_LUA:
            code = _strip_lua_comments(path.read_text(encoding="utf-8"))
            for lineno, line in enumerate(code.splitlines(), 1):
                if "hyprctl" not in line:
                    continue
                # Flatten a simple single-line call; reject anything else.
                if not allowed.search(line):
                    self.fail(
                        f"{path.relative_to(ROOT)}:{lineno} has a hyprctl "
                        f"call that is not hl.exec_cmd/hl.dsp.exec_cmd: {line!r}"
                    )

    def test_shell_lua_declares_layer_rules_natively(self):
        text = (ROOT / "capstan-shell" / "hyprland" / "capstan-shell.lua").read_text(
            encoding="utf-8"
        )
        code = _strip_lua_comments(text)
        self.assertIn("hl.layer_rule", code)
        for ns in LAYER_NAMESPACES:
            pattern = (
                r"hl\.layer_rule\(\s*\{\s*match\s*=\s*\{\s*namespace\s*=\s*"
                + re.escape(f'"{ns}"')
                + r"\s*\}\s*,\s*no_anim\s*=\s*true\s*\}\s*\)"
            )
            self.assertRegex(
                code,
                pattern,
                f"missing native no_anim layer rule for {ns}",
            )

    def test_shipped_conf_has_no_live_layerrule(self):
        # The session hyprland.lua applies live `layerrule =` lines from
        # capstan-shell.conf with os.execute("hyprctl keyword ...") on
        # hyprland.start, which deadlocks. Keep those lines commented.
        pat = re.compile(r"^layerrule\s*=")
        for path in SHIPPED_CONF:
            if not path.is_file():
                continue
            for lineno, line in enumerate(_live_conf_lines(path.read_text(encoding="utf-8")), 1):
                self.assertFalse(
                    pat.match(line),
                    f"{path.relative_to(ROOT)} has a live layerrule (line {lineno}): {line}",
                )


if __name__ == "__main__":
    unittest.main()
