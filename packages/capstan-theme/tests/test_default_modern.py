# SPDX-License-Identifier: MIT
"""Capstan 0.8.0: the shipped default theme is modern."""
import pathlib
import subprocess
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
REPO = HERE.parent.parent


def pkgvar(expr):
    return subprocess.run(["bash", "-c", f'source PKGBUILD >/dev/null 2>&1; {expr}'], cwd=HERE,
                          capture_output=True, text=True, check=True).stdout


class DefaultModern(unittest.TestCase):
    def test_marker_file(self):
        self.assertEqual((HERE / "DEFAULT").read_text(), "modern\n")

    def test_cli_builtin_default(self):
        self.assertRegex((HERE / "capstan-theme").read_text(), r'(?m)^DEFAULT_THEME = "modern"$')

    def test_default_theme_is_a_dependency(self):
        deps = pkgvar('printf "%s\\n" "${depends[@]}"').split()
        self.assertIn("capstan-theme-modern", deps)
        self.assertIn("capstan-theme-tokyo-night", deps)   # BASE_THEME, the key fallback

    def test_skel_foot_link_never_dangles(self):
        # modern ships no foot.ini: skel's foot theme.ini points at midnight-gold's until the first set
        text = (HERE / "PKGBUILD").read_text()
        self.assertIn('[ -f "$startdir/../capstan-theme-$def/theme/foot.ini" ] || foot_theme=midnight-gold', text)
        self.assertFalse((REPO / "packages/capstan-theme-modern/theme/foot.ini").exists())
        self.assertTrue((REPO / "packages/capstan-theme-midnight-gold/theme/foot.ini").is_file())

    def test_image_default_follows(self):
        for f in ("image/config.env", "image/setup-in-chroot.sh"):
            self.assertRegex((REPO / f).read_text(), r"CAPSTAN_THEME=\$\{CAPSTAN_THEME:-modern\}", f)


if __name__ == "__main__":
    unittest.main()
