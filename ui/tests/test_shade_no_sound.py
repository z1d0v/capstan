"""Quick settings (shade): no sound-adjustment section in any theme or control style."""
from __future__ import annotations

import unittest

import cairo

from capstan_shell import shade as S
from capstan_shell.statusbar import BarState

from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml
from testsupport.themes import theme_dir, theme_dirs as _theme_dirs  # noqa: E402

SOUND_WORDS = ("sound", "remaster", "DSEE", "equalizer", "phase", "replaygain", "ReplayGain",
               "volume leveling", "normalizer", "DSP", "bit-perfect")


def _drawn_texts(model) -> list[str]:
    import capstan_ui.text as text_mod

    drawn: list[str] = []
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    cr = cairo.Context(surf)
    orig = text_mod.show_text

    def spy(cr, x, y, t, *a, **k):
        drawn.append(str(t))
        return orig(cr, x, y, t, *a, **k)

    patched = []
    for mod in (text_mod, S):
        if getattr(mod, "show_text", None) is orig:
            mod.show_text = spy
            patched.append(mod)
    try:
        S.draw_shade(cr, BarState(clock="12:54", battery=80, route="se"), model)
    finally:
        for mod in patched:
            mod.show_text = orig
    return drawn


class ShadeHasNoSoundTests(unittest.TestCase):
    def _check(self, label: str):
        model = S.ShadeModel(route="se", eq_preset="warm", dcpl=True, dsee=True, normalizer=True,
                             replaygain=True, remaster=True, remaster_available=True, brightness=128)
        ids = [rid for rid, _ in S.layout_shade(model).hits]
        self.assertFalse([i for i in ids if i.startswith("sound")], label)
        for want in ("gain:normal", "brightness", "timeout:120", "power:poweroff", "settings"):
            self.assertIn(want, ids, label)
        self.assertFalse([i for i in ids if "theme" in i], label)  # theme selection is Settings-only
        texts = _drawn_texts(model)
        self.assertTrue(texts, label)
        for t in texts:
            for word in SOUND_WORDS:
                self.assertNotIn(word.lower(), t.lower(), f"{label}: {t!r}")
        # settings keeps its extra group gap after the power row
        rects = dict(S.layout_shade(model).hits)
        power_bottom = max(r[1] + r[3] for i, r in rects.items() if i.startswith("power:"))
        self.assertGreaterEqual(rects["settings"][1] - power_bottom, S.SETTINGS_AFTER_POWER - 0.5, label)
        # no gap under the settings button: the panel ends one pad below it
        self.assertLessEqual(S.shade_panel_height(model) - S._shade_content_height(model), 0.5, label)

    def test_toggle_and_pad_styles(self):
        for name, toml in (("toggle", TOGGLE_TOML), ("pads", PAD_TOML)):
            with load_toml(toml):
                self._check(name)

    def test_every_shipped_theme(self):
        dirs = _theme_dirs()
        self.assertTrue(dirs)
        for root in dirs:
            with theme_dir(root):
                self._check(str(root))


if __name__ == "__main__":
    unittest.main()
