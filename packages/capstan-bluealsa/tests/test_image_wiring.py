"""The image ships the whole Bluetooth audio stack: package listed, units preset-enabled, MPD snippet included,
and setup-in-chroot.sh checks the same paths the PKGBUILD installs."""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


class ImageWiring(unittest.TestCase):
    def test_package_in_base_list(self):
        pkgs = [ln.strip() for ln in read("image/base.packages").splitlines() if ln.strip() and not ln.startswith("#")]
        self.assertIn("capstan-bluealsa", pkgs)

    def test_base_list_comment_matches_pkgbuild(self):
        pb = read("packages/capstan-bluealsa/PKGBUILD")
        ver = re.search(r"^pkgver=(\S+)", pb, re.M).group(1)
        rel = re.search(r"^pkgrel=(\S+)", pb, re.M).group(1)
        self.assertIn(f"# capstan-bluealsa {ver}-{rel} ", read("image/base.packages"))

    def test_units_enabled_by_preset(self):
        preset = read("packages/capstan-base/80-capstan.preset").splitlines()
        for unit in ("bluealsa.service", "capstan-bt-codec.service"):
            self.assertIn(f"enable {unit}", preset)
        self.assertNotIn("enable bluealsa-aplay.service", preset)

    def test_mpd_includes_bluetooth_output(self):
        self.assertIn('include_optional "/etc/capstan/mpd/bluetooth.conf"', read("image/files/mpd-user.conf"))

    def test_setup_checks_installed_paths(self):
        """Every Capstan file the PKGBUILD installs is checked by name, unit files through is-enabled."""
        pb = read("packages/capstan-bluealsa/PKGBUILD")
        setup = read("image/setup-in-chroot.sh")
        installed = re.findall(r'\$pkgdir(/[^"\s]+)"', pb)
        self.assertTrue(installed)
        for path in installed:
            if path.startswith("/usr/share/licenses/"):
                continue
            if re.fullmatch(r"/usr/lib/systemd/system/[^/]+\.service", path):
                continue  # unit files: setup checks them with systemctl is-enabled (below)
            self.assertIn(path, setup, path)
        for unit in ("bluealsa.service", "capstan-bt-codec.service"):
            self.assertRegex(setup, r"for unit in [^\n]*" + re.escape(unit))
        self.assertIn("/usr/bin/bluealsad", setup)
        self.assertIn("/usr/bin/bluealsad", read("packages/capstan-bluealsa/bluealsa-capstan.conf"))


if __name__ == "__main__":
    unittest.main()
