"""Package layering: lower layers never import the layers built on them."""
import ast
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def imported_packages(pkg_dir: Path) -> dict[str, set[str]]:
    """Top-level package names each module imports, function-local imports included."""
    out: dict[str, set[str]] = {}
    for f in sorted(pkg_dir.glob("*.py")):
        names: set[str] = set()
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
        out[f.name] = names
    return out


class ToolkitLayerTests(unittest.TestCase):
    UPPER = {"capstan_shell", "capstan_settings", "capstan_widgets", "capstan_player_ui", "capstan_player", "capstan_library"}

    def test_toolkit_imports_no_upper_package(self):
        bad = {m: sorted(n & self.UPPER) for m, n in imported_packages(ROOT / "capstan-ui" / "capstan_ui").items() if n & self.UPPER}
        self.assertEqual(bad, {})


def player_imports(name: str) -> set[str]:
    """capstan_player_ui modules one player module imports (relative or absolute)."""
    src = (ROOT / "capstan-widgets" / "capstan_player_ui" / f"{name}.py").read_text(encoding="utf-8")
    out: set[str] = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1:
                out.update([node.module.split(".")[0]] if node.module else [a.name for a in node.names])
            elif node.module == "capstan_player_ui":
                out.update(a.name for a in node.names)
            elif node.module and node.module.startswith("capstan_player_ui."):
                out.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import):
            out.update(a.name.split(".")[1] for a in node.names if a.name.startswith("capstan_player_ui."))
    return out


class PlayerGeometryLayerTests(unittest.TestCase):
    """Geometry and state modules sit below the painters: no imports of render_*, dock or listview."""
    LOWER = ("layout", "model", "eq", "phase", "soundpage", "vinyl", "listpage", "libctl",
             "geometry_help", "geometry_library")

    def test_no_back_imports(self):
        bad = {}
        for name in self.LOWER:
            hits = sorted(m for m in player_imports(name)
                          if m.startswith("render") or m in ("dock", "listview", "listcache", "app"))
            if hits:
                bad[name] = hits
        self.assertEqual(bad, {})

    def test_library_metrics_mirror_the_geometry(self):
        from capstan_player_ui import geometry_library as G
        from capstan_player_ui import render_library as RL
        for has_mini in (False, True):
            RL._apply_library_metrics(has_mini=has_mini)
            for k in ("COVER", "GRID_W", "RAIL_W", "CONTENT_BOTTOM", "ARTIST_ROW_H"):
                self.assertEqual(getattr(RL, k), getattr(G, k), k)
        self.assertIs(RL.album_cell_h, G.album_cell_h)

    def test_dock_style_hooks_run_in_order(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui import render_library  # noqa: F401 (registers its hook)
        self.assertEqual(list(L._DOCK_STYLE_HOOKS)[:3], ["dock", "geometry_library", "render_library"])


class ShellLayerTests(unittest.TestCase):
    def test_shell_modules_import_no_settings(self):
        """Only the entry point (capstan_shell.__main__) wires in capstan-settings."""
        mods = imported_packages(ROOT / "capstan-shell" / "capstan_shell")
        bad = sorted(m for m, n in mods.items() if "capstan_settings" in n and m != "__main__.py")
        self.assertEqual(bad, [])

    def test_entry_point_installs_the_settings_opener(self):
        from capstan_shell import __main__ as entry
        from capstan_shell import chrome
        saved = chrome._settings_opener
        try:
            with mock.patch.object(chrome, "main", return_value=0):
                self.assertEqual(entry.run(), 0)
            self.assertIs(chrome._settings_opener, entry._open_settings)
            with mock.patch("capstan_settings.launch.open_settings_async") as fn:
                done = object()
                entry._open_settings("hub", done)
            fn.assert_called_once_with("hub", done)
        finally:
            chrome.set_settings_opener(saved)

    def test_no_opener_closes_the_shade(self):
        from capstan_shell import chrome
        saved = chrome._settings_opener
        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app.shade = None
        app._glib = None
        closed = []
        app.close_shade = lambda: closed.append(1)
        try:
            chrome.set_settings_opener(None)
            app._open_settings_from_shade("hub")
        finally:
            chrome.set_settings_opener(saved)
        self.assertEqual(closed, [1])


class HeaderStatusSourceTests(unittest.TestCase):
    def setUp(self):
        from capstan_ui import header
        self.h = header
        self.saved = (header._CLOCK_SOURCE, header._BATTERY_PCT_SOURCE, header._STATUS_CACHE, header._STATUS_OVERRIDE)
        header.set_status_override(None)
        header._STATUS_CACHE = (0.0, None)

    def tearDown(self):
        h = self.h
        h._CLOCK_SOURCE, h._BATTERY_PCT_SOURCE, h._STATUS_CACHE, h._STATUS_OVERRIDE = self.saved

    def test_injected_sources(self):
        self.h.set_status_sources(clock=lambda: "07:05", battery_pct=lambda: 81.6)
        self.assertEqual(self.h.status_clock_battery(), ("07:05", "81%"))

    def test_no_battery_source_and_failing_source_show_no_battery(self):
        self.h.set_status_sources()
        self.assertIsNone(self.h.status_battery())
        self.h._STATUS_CACHE = (0.0, None)
        self.h.set_status_sources(battery_pct=lambda: 1 / 0)
        self.assertIsNone(self.h.status_battery())
        self.assertRegex(self.h.status_clock_battery()[0], r"^\d\d:\d\d$")

    def test_player_installs_the_shell_readers(self):
        from capstan_player_ui import render as R
        R._install_status_sources()
        with mock.patch("capstan_shell.sysctl.load_system", return_value={"battery_pct": 42}), \
                mock.patch("capstan_shell.statusbar.clock_24h", return_value="12:34"):
            self.assertEqual(self.h.status_clock_battery(), ("12:34", "42%"))


def module_graph(pkg_dir: Path, pkg: str) -> dict[str, set[str]]:
    """Intra-package import edges (relative and absolute, function-local included)."""
    names = {f.stem for f in pkg_dir.glob("*.py")}
    graph: dict[str, set[str]] = {}
    for f in pkg_dir.glob("*.py"):
        out: set[str] = set()
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                if node.level == 1:
                    cands = [node.module.split(".")[0]] if node.module else [a.name for a in node.names]
                elif node.module == pkg:
                    cands = [a.name for a in node.names]
                elif node.module and node.module.startswith(pkg + "."):
                    cands = [node.module.split(".")[1]]
                else:
                    cands = []
            elif isinstance(node, ast.Import):
                cands = [a.name.split(".")[1] for a in node.names if a.name.startswith(pkg + ".")]
            else:
                continue
            out.update(c for c in cands if c in names and c != f.stem)
        graph[f.stem] = out
    return graph


def cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Strongly connected components with more than one module (Tarjan)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []

    def visit(v: str) -> None:
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w in graph[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return out


class NoCycleTests(unittest.TestCase):
    PACKAGES = (
        ("capstan-ui/capstan_ui", "capstan_ui"),
        ("capstan-widgets/capstan_widgets", "capstan_widgets"),
        ("capstan-settings/capstan_settings", "capstan_settings"),
        ("capstan-shell/capstan_shell", "capstan_shell"),
    )

    def test_no_import_cycles(self):
        for rel, pkg in self.PACKAGES:
            with self.subTest(pkg=pkg):
                self.assertEqual(cycles(module_graph(ROOT / rel, pkg)), [])


if __name__ == "__main__":
    unittest.main()
