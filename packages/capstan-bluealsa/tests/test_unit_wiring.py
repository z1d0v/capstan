"""SH-49: the packaged Bluetooth audio stack is the working NW-WM1AM2 setup, wired so it does not depend on
enable links: bluetooth.service wants BlueALSA and capstan-bt-codec (5.0.0-9), both stay Requisite=/PartOf=
bluetooth.service (off with the radio), the bluealsad options, codec policy and MPD output are the ones on the
player (capstan-bluealsa 5.0.0-8, checked by hash on 2026-11-30), and nothing is tied to the device-local
capstan-late.target (perf-audit-review X7)."""
import hashlib
import os
import re
import unittest

HERE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

# sha256 of the Capstan files as installed on the player (capstan-bluealsa 5.0.0-8, read back 2026-11-30 17:3x WET).
# 5.0.0-9 must ship them unchanged; only bluetooth-capstan.conf is new.
DEVICE_SHA256 = {
    "capstan-bt-codec": "13e06301b8957f24afb43de0286a5b621fec37e552e46c08fe3c11da2d229c84",
    "capstan-bt-codec.service": "a8c049c2bea22cdcddcafa8db653b12565a3aa39d78f75cee324438ce9743c6a",
    "bluealsa-capstan.conf": "b086ba03d480693779bbdb114a1db55de997924f199ab363009097584be4ffef",
    "bluetooth.conf": "b171488005cf7c1d7bc259d55c11d62c8ae92bf153f7355372b10dc4fda424bc",
    "mpd-bluetooth.conf": "58ec820c108211ffb4da7aab2c045de275d4b47ba289e81b32376f3d0aba1c44",
}
BLUEALSAD_ARGS = "-S -p a2dp-source --all-codecs --initial-volume=40 --ldac-quality=high --ldac-abr"


def read(rel, base=HERE):
    with open(os.path.join(base, rel), encoding="utf-8") as f:
        return f.read()


def sha(rel):
    with open(os.path.join(HERE, rel), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def unit(rel):
    """A systemd unit/drop-in -> {section: {key: [values in order]}} (repeated keys kept, '' resets kept too)."""
    out, sec = {}, None
    for ln in read(rel).splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(("#", ";")):
            continue
        m = re.fullmatch(r"\[(.+)\]", ln)
        if m:
            sec = out.setdefault(m.group(1), {})
            continue
        k, _, v = ln.partition("=")
        sec.setdefault(k.strip(), []).append(v.strip())
    return out


def words(values):
    return " ".join(values or []).split()


class PkgbuildSources(unittest.TestCase):
    def setUp(self):
        self.pb = read("PKGBUILD")

    def sources(self):
        src = re.search(r"^source=\((.*?)\)", self.pb, re.M | re.S).group(1)
        sums = re.search(r"^sha256sums=\((.*?)\)", self.pb, re.M | re.S).group(1)
        return re.findall(r"'([^']+)'|\"([^\"]+)\"", src), re.findall(r"'([0-9a-f]{64})'", sums)

    def test_version_is_11(self):
        self.assertRegex(self.pb, r"(?m)^pkgver=5\.0\.0$")
        self.assertRegex(self.pb, r"(?m)^pkgrel=11$")

    def test_local_sources_pinned(self):
        srcs, sums = self.sources()
        names = [a or b for a, b in srcs]
        self.assertEqual(len(names), len(sums))
        for name, want in zip(names, sums, strict=True):
            if "::" in name:
                continue  # the upstream tarball
            self.assertEqual(sha(name), want, name)

    def test_device_files_unchanged(self):
        for name, want in DEVICE_SHA256.items():
            self.assertEqual(sha(name), want, f"{name} differs from what the player runs")
        _srcs, sums = self.sources()
        for want in DEVICE_SHA256.values():
            self.assertIn(want, sums)

    def test_same_build_as_the_player(self):
        self.assertIn("e1249cbebd24925c977814f62adab71f2ebd771e28e6a4ac58bb1ac97ce3beb5", self.pb)  # bluez-alsa v5.0.0
        for flag in ("--enable-aac", "--enable-aptx", "--enable-aptx-hd", "--with-libfreeaptx", "--enable-ldac",
                     "--enable-systemd"):
            self.assertIn(flag, self.pb)
        self.assertNotIn("--enable-a2dp-sink", self.pb)

    def test_installs_the_bluetooth_service_dropin(self):
        self.assertIn('"$srcdir/bluetooth-capstan.conf" "$pkgdir/usr/lib/systemd/system/bluetooth.service.d/'
                      'capstan-bluealsa.conf"', self.pb)


class UnitWiring(unittest.TestCase):
    def test_bluetooth_service_wants_the_stack(self):
        u = unit("bluetooth-capstan.conf")
        self.assertEqual(set(u), {"Unit"})  # only Wants: nothing about bluetoothd itself changes
        self.assertEqual(set(u["Unit"]), {"Wants"})
        self.assertEqual(set(words(u["Unit"]["Wants"])), {"bluealsa.service", "capstan-bt-codec.service"})

    def test_both_units_follow_bluetooth_service(self):
        for rel in ("bluealsa-capstan.conf", "capstan-bt-codec.service"):
            u = unit(rel)["Unit"]
            for key in ("Requisite", "PartOf", "After"):
                self.assertIn("bluetooth.service", words(u.get(key)), f"{rel} {key}")
            self.assertNotIn("Requires", u, rel)  # Requires= would start bluetoothd (the radio) by itself

    def test_bluealsad_options(self):
        svc = unit("bluealsa-capstan.conf")["Service"]["ExecStart"]
        self.assertEqual(svc[0], "", "the drop-in must clear the upstream ExecStart first")
        self.assertEqual(svc[1:], [f"/usr/bin/bluealsad {BLUEALSAD_ARGS}"])
        self.assertIn(f"bluealsad {BLUEALSAD_ARGS}", read("docs/RADIO.md", ROOT))

    def test_codec_policy_daemon_unit(self):
        u = unit("capstan-bt-codec.service")
        self.assertIn("bluealsa.service", words(u["Unit"]["Wants"]))
        self.assertIn("bluealsa.service", words(u["Unit"]["After"]))
        self.assertEqual(u["Service"]["ExecStart"], ["/usr/bin/capstan-bt-codec daemon"])
        self.assertEqual(u["Service"]["ExecStopPost"], ["/usr/bin/capstan-bt-codec clear"])
        self.assertIn("PYTHONUNBUFFERED=1", u["Service"]["Environment"])
        self.assertEqual(u["Install"]["WantedBy"], ["bluetooth.service"])

    def test_not_tied_to_the_device_local_late_target(self):
        def code(txt):  # comments may explain the history; only live lines count
            return "\n".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith("#"))

        for rel in ("bluealsa-capstan.conf", "capstan-bt-codec.service", "bluetooth-capstan.conf", "PKGBUILD"):
            self.assertNotIn("capstan-late", code(read(rel)), rel)
        self.assertNotIn("capstan-late", code(read("packages/capstan-base/80-capstan.preset", ROOT)))

    def test_sink_player_not_started(self):
        self.assertNotIn("bluealsa-aplay", " ".join(words(unit("bluetooth-capstan.conf")["Unit"]["Wants"])))
        self.assertNotIn("enable bluealsa-aplay.service", read("packages/capstan-base/80-capstan.preset", ROOT))


class PolicyFiles(unittest.TestCase):
    def test_codec_order_and_output_defaults(self):
        import configparser

        c = configparser.ConfigParser()
        c.read_string(read("bluetooth.conf"))
        self.assertEqual(c["codec"]["order"].split(), ["LDAC", "aptX-HD", "aptX", "AAC", "SBC"])
        self.assertEqual(c["output"]["auto_switch"], "yes")
        self.assertEqual(c["output"]["pause_on_disconnect"], "yes")
        self.assertEqual(list(c["devices"]), [])  # only the commented placeholder

    def test_no_real_address_shipped(self):
        for rel in ("bluetooth.conf", "bluetooth-capstan.conf", "bluealsa-capstan.conf", "capstan-bt-codec.service",
                    "mpd-bluetooth.conf"):
            for mac in re.findall(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", read(rel)):
                self.assertEqual(mac, "00:11:22:33:44:55", rel)

    def test_mpd_bluetooth_output(self):
        txt = read("mpd-bluetooth.conf")
        for line in ('type            "alsa"', 'name            "bluetooth"', 'device          "bluealsa"',
                     'mixer_type      "none"', 'enabled         "no"'):
            self.assertIn(line, txt)

    def test_play_pause_mapping(self):
        """The headphone's AVRCP keys: PLAYPAUSE toggles, PLAY plays, PAUSE and STOP pause (keep the position)."""
        src = read("capstan-bt-codec")
        keys = re.search(r"AVRCP_KEYS = (\{.*?\})", src, re.S).group(1)
        import ast

        m = ast.literal_eval(keys)
        self.assertEqual((m[164], m[200], m[207], m[201], m[166]), ("toggle", "play", "play", "pause", "stop"))
        self.assertEqual((m[163], m[165], m[115], m[114]), ("next", "previous", "volup", "voldown"))


class DiagScript(unittest.TestCase):
    def test_check_script_matches_the_package(self):
        s = read("tools/diag/bt-stack-check.sh", ROOT)
        self.assertIn("/usr/lib/systemd/system/bluetooth.service.d/capstan-bluealsa.conf", s)
        self.assertIn(f'want_args="{BLUEALSAD_ARGS}"', s)
        self.assertIn('include_optional "/etc/capstan/mpd/bluetooth.conf"', s)
        for verb in ("pair", "connect", "mpc play", "systemctl start", "systemctl stop", "systemctl restart"):
            self.assertNotIn(verb + " ", s.replace("never pairs, connects", ""), verb)


if __name__ == "__main__":
    unittest.main()
