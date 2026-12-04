"""capstan_ui.config: one table for every CAPSTAN_* variable, and the one reader."""
from __future__ import annotations

import ast
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from capstan_ui import config

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("capstan-ui", "capstan-widgets", "capstan-shell", "capstan-settings", "capstan-player")


def _sources():
    for pkg in PACKAGES:
        for p in sorted((ROOT / pkg).rglob("*.py")):
            if "__pycache__" not in p.parts and p.name != "config.py":
                yield p


class ConfigTests(unittest.TestCase):
    def test_every_variable_named_in_the_code_is_in_the_table(self):
        named = set()
        for p in _sources():
            named.update(re.findall(r'"(CAPSTAN_[A-Z0-9_]+)"', p.read_text(encoding="utf-8")))
        self.assertEqual(sorted(named - set(config.BY_NAME)), [])

    def test_no_stale_rows(self):
        named = set()
        for p in _sources():
            named.update(re.findall(r'"(CAPSTAN_[A-Z0-9_]+)"', p.read_text(encoding="utf-8")))
        self.assertEqual(sorted(set(config.BY_NAME) - named), [])

    def test_table_is_sorted_and_unique(self):
        names = [k.name for k in config.KNOBS]
        self.assertEqual(names, sorted(set(names)))
        for k in config.KNOBS:
            self.assertIn(k.group, {"player", "status", "ui", "settings", "shell", "widgets", "dev"}, k.name)
            self.assertTrue(k.doc and k.default, k.name)

    def test_reads_go_through_config(self):
        direct = []
        for p in _sources():
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if (isinstance(n, ast.Call) and ast.unparse(n.func) == "os.environ.get" and n.args
                        and isinstance(n.args[0], ast.Constant) and str(n.args[0].value).startswith("CAPSTAN_")):
                    direct.append(f"{p.relative_to(ROOT)}:{n.lineno}")
        self.assertEqual(direct, [])

    def test_get_follows_the_environment_live(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_TRACE": "1"}):
            self.assertEqual(config.get("CAPSTAN_TRACE"), "1")
        with mock.patch.dict(os.environ, clear=False):
            os.environ.pop("CAPSTAN_TRACE", None)
            self.assertIsNone(config.get("CAPSTAN_TRACE"))
            self.assertEqual(config.get("CAPSTAN_TRACE", "x"), "x")

    @unittest.skipUnless((ROOT / "docs" / "CONFIG.md").exists(), "docs are not part of the public tree")
    def test_docs_table_is_current(self):
        text = (ROOT / "docs" / "CONFIG.md").read_text(encoding="utf-8")
        self.assertIn(config.markdown(), text)


if __name__ == "__main__":
    unittest.main()
