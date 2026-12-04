#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys publishes the socket commands it answers (system.json "capabilities"), so the settings app does not
probe a verb it lacks (the boot-time "unknown cmd 'usb'"). The list matches handle_cmd. Box only."""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import sys
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_sys_caps", str(PKG / "capstan-sys"))
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(m)


def handled_cmds():
    """String constants handle_cmd compares cmd with (cmd == "x", cmd in ("x", ...), cmd in RADIO_CMDS)."""
    tree = ast.parse((PKG / "capstan-sys").read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "handle_cmd")
    out = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "cmd":
            for comp in node.comparators:
                if isinstance(comp, ast.Constant) and isinstance(comp.value, str):
                    out.add(comp.value)
                elif isinstance(comp, (ast.Tuple, ast.List)):
                    out.update(e.value for e in comp.elts if isinstance(e, ast.Constant))
                elif isinstance(comp, ast.Name):
                    out.update(getattr(m, comp.id))
    return out


class Capabilities(unittest.TestCase):
    def test_list_matches_handle_cmd(self):
        handled = handled_cmds() - {"stat"}          # "stat" is an alias of status
        self.assertEqual(set(m.SOCKET_CMDS), handled)

    def test_usb_is_not_advertised(self):
        self.assertNotIn("usb", m.SOCKET_CMDS)

    def test_settings_reads_it_as_no_usb_verb(self):
        shell = REPO / "ui" / "capstan-shell"
        if not (shell / "capstan_shell" / "sysctl.py").exists():
            self.skipTest("no ui/ tree")
        sys.path.insert(0, str(REPO / "ui" / "capstan-ui"))
        sys.path.insert(0, str(shell))
        try:
            from capstan_shell import sysctl
        except ImportError as e:            # the UI toolkit's own deps (gi) may be missing on a bare box
            self.skipTest(f"capstan_shell not importable: {e}")
        self.assertIs(sysctl.usb_listed_in_capabilities(list(m.SOCKET_CMDS)), False)


if __name__ == "__main__":
    unittest.main()
