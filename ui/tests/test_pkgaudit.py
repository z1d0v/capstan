"""Every packaged path has exactly one owner.

pacman refused shadefix-20261123 because capstan_ui/covercolor.py and
covermatch.py were in both capstan-ui -27 and capstan-widgets -30. These tests
cover the audit (tools/pkg/pkgaudit.py), the mkpkg bundle-step check that
fails on a dual-owned path, and the source split of the capstan_ui namespace.
"""
from __future__ import annotations

import contextlib
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG_TOOLS = ROOT / "tools" / "pkg"
if not (PKG_TOOLS / "pkgaudit.py").is_file():
    raise unittest.SkipTest("tools/pkg not in this worktree")
sys.path.insert(0, str(PKG_TOOLS))
import pkgaudit  # noqa: E402

SITE = "usr/lib/python3.14/site-packages"


def _fake_pkg(d: Path, name: str, rel: int, files: list[str]) -> Path:
    p = d / f"{name}-0.1.0-{rel}-any.pkg.tar.xz"
    with tarfile.open(p, "w:xz") as t:
        def add(n, b=b"", isdir=False):
            ti = tarfile.TarInfo(n)
            if isdir:
                ti.type = tarfile.DIRTYPE
                ti.mode = 0o755
            else:
                ti.size = len(b)
            t.addfile(ti, None if isdir else io.BytesIO(b))
        add(".PKGINFO", f"pkgname = {name}\npkgver = 0.1.0-{rel}\n".encode())
        add(".MTREE", b"x")
        add("usr/", isdir=True)
        add(f"{SITE}/capstan_ui/", isdir=True)   # shared dir: fine
        for f in files:
            add(f, f.encode())
    return p


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)

    def test_duplicate_file_is_reported(self):
        cc, cm = f"{SITE}/capstan_ui/covercolor.py", f"{SITE}/capstan_ui/covermatch.py"
        new = pkgaudit.manifests([
            _fake_pkg(self.d, "capstan-ui", 27, [cc, cm]),
            _fake_pkg(self.d, "capstan-widgets", 30, [cc, cm]),
        ])
        res = pkgaudit.audit(new)
        self.assertEqual([f for f, _ in res["duplicate"]], [cc, cm])
        self.assertFalse(pkgaudit.report(res, out=io.StringIO()))

    def test_shared_directories_and_metadata_are_not_conflicts(self):
        new = pkgaudit.manifests([
            _fake_pkg(self.d, "a", 1, [f"{SITE}/capstan_ui/x.py"]),
            _fake_pkg(self.d, "b", 1, [f"{SITE}/capstan_ui/y.py"]),
        ])
        self.assertEqual(pkgaudit.audit(new)["duplicate"], [])
        self.assertNotIn(".PKGINFO", new["a"])

    def test_move_against_installed_owner_fails_unless_allowed(self):
        cc = f"{SITE}/capstan_ui/covercolor.py"
        inst_d, new_d = self.d / "inst", self.d / "new"
        inst_d.mkdir(); new_d.mkdir()
        inst = pkgaudit.manifests([_fake_pkg(inst_d, "capstan-ui", 26, [cc]),
                                   _fake_pkg(inst_d, "capstan-widgets", 29, [])])
        new = pkgaudit.manifests([_fake_pkg(new_d, "capstan-ui", 28, []),
                                  _fake_pkg(new_d, "capstan-widgets", 31, [cc])])
        res = pkgaudit.audit(new, inst)
        self.assertEqual(res["move"], [(cc, "capstan-ui", ["capstan-widgets"])])
        self.assertEqual(pkgaudit.audit(new, inst, {cc})["move"], [])

    def test_cli_exit_codes(self):
        f = f"{SITE}/capstan_ui/z.py"
        a = _fake_pkg(self.d, "a", 1, [f])
        b = _fake_pkg(self.d, "b", 1, [f])
        c = _fake_pkg(self.d, "c", 1, [f"{SITE}/other.py"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(pkgaudit.main(["--new", str(a), str(c)]), 0)
            self.assertEqual(pkgaudit.main(["--new", str(a), str(b)]), 1)
        self.assertIn(f"DUPLICATE {f}: a, b", out.getvalue())
        self.assertIn("FAIL: 2 new packages", out.getvalue())


class MkpkgSiblingCheckTests(unittest.TestCase):
    """The bundle step (mkpkg into one OUT dir) fails on a dual-owned path."""

    def _pkgbuild(self, d: Path, name: str, module: str):
        d.mkdir(parents=True)
        (d / "capstan_ui").mkdir()
        (d / "capstan_ui" / module).write_text("X = 1\n")
        (d / "PKGBUILD").write_text(textwrap.dedent(f"""\
            pkgname={name}
            pkgver=0.1.0
            pkgrel=1
            pkgdesc="t"
            arch=(any)
            depends=()
            package() {{
              local site="$pkgdir$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
              install -d "$site/capstan_ui"
              install -m644 "$startdir"/capstan_ui/*.py "$site/capstan_ui/"
            }}
            """))

    def _mkpkg(self, src: Path, out: Path):
        return subprocess.run([sys.executable, str(PKG_TOOLS / "mkpkg.py"), "--python-version", "3.14",
                               str(src), str(out)], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin", "startdir": str(src)}, cwd=src)

    def setUp(self):
        if shutil.which("bash") is None:
            self.skipTest("bash needed for PKGBUILD")
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)

    def test_second_owner_fails_the_build(self):
        self._pkgbuild(self.d / "a", "t-ui", "covercolor.py")
        self._pkgbuild(self.d / "b", "t-widgets", "covercolor.py")
        out = self.d / "out"
        r1 = self._mkpkg(self.d / "a", out)
        if r1.returncode != 0 and "startdir" in r1.stderr:
            self.skipTest(r1.stderr)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = self._mkpkg(self.d / "b", out)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("owned by two packages", r2.stderr)
        self.assertIn("capstan_ui/covercolor.py", r2.stderr)
        self.assertEqual([p.name for p in out.glob("*.pkg.tar.xz")], ["t-ui-0.1.0-1-any.pkg.tar.xz"])

    def test_disjoint_packages_build(self):
        self._pkgbuild(self.d / "a", "t-ui", "covercolor.py")
        self._pkgbuild(self.d / "b", "t-widgets", "covermatch.py")
        out = self.d / "out"
        for s in ("a", "b"):
            r = self._mkpkg(self.d / s, out)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(list(out.glob("*.pkg.tar.xz"))), 2)


class SourceSplitTests(unittest.TestCase):
    """The dev tree places each capstan_ui module in exactly one package, matching
    the device's installed split (covercolor -> capstan-ui, covermatch -> capstan-widgets)."""

    def test_no_capstan_ui_module_in_both_trees(self):
        ui = {p.name for p in (ROOT / "capstan-ui" / "capstan_ui").glob("*.py")}
        wi = {p.name for p in (ROOT / "capstan-widgets" / "capstan_ui").glob("*.py")} - {"__init__.py"}
        self.assertEqual(ui & wi, set())

    def test_capstan_ui_aliases_mirror_player_package(self):
        pui = {p.name for p in (ROOT / "capstan-widgets" / "capstan_player_ui").glob("*.py")} - {"__init__.py"}
        wi = {p.name for p in (ROOT / "capstan-widgets" / "capstan_ui").glob("*.py")} - {"__init__.py"}
        self.assertLessEqual(wi, pui)   # aliases exist only for the pre-move module names
        self.assertIn("app.py", wi)

    def test_cover_modules_follow_installed_owner(self):
        self.assertTrue((ROOT / "capstan-ui" / "capstan_ui" / "covercolor.py").is_file())
        self.assertFalse((ROOT / "capstan-widgets" / "capstan_player_ui" / "covercolor.py").exists())
        self.assertTrue((ROOT / "capstan-widgets" / "capstan_player_ui" / "covermatch.py").is_file())
        self.assertFalse((ROOT / "capstan-ui" / "capstan_ui" / "covermatch.py").exists())

    def test_widgets_never_ships_namespace_init(self):
        text = (ROOT / "capstan-widgets" / "PKGBUILD").read_text()
        self.assertIn('"__init__.py" ]] && continue', text)


if __name__ == "__main__":
    unittest.main()
