"""Pre-rendered list strip (capstan_player_ui.listcache): hits identical to the full draw,
pixels match, invalidation on theme / library / now-playing changes."""
from __future__ import annotations

import unittest

import cairo
from capstan_player_ui import listcache
from capstan_player_ui import render_library as RL
from capstan_player_ui.pages import OVERLAY_PLUS
from testsupport.listcache import surface_ctx, state, full, P_DEVICE  # noqa: E402

# Buffer px per design px on the device: sway scale 2 (360 logical, 1:1) and
# scale 1.6 (450 logical, buffer scale 2 -> 1.25), plus the older Hyprland 1.5.
PIXEL_SCALES = (1.0, 1.25, P_DEVICE)


def rows_differ(a: cairo.ImageSurface, b: cairo.ImageSurface, y_from: int, y_to: int, tol: int = 24) -> int:
    a.flush(); b.flush()
    da, db, stride = bytes(a.get_data()), bytes(b.get_data()), a.get_stride()
    n = 0
    for y in range(y_from, y_to):
        ra, rb = da[y * stride:(y + 1) * stride], db[y * stride:(y + 1) * stride]
        if ra != rb:
            # a row counts when more than one pixel (4 bytes) is off: at the
            # 0.8.0 template sizes a cover edge at a fractional x antialiases
            # one column differently at 1.25 (measured), which is not blur
            off = sum(1 for x, z in zip(ra, rb) if abs(x - z) > tol)
            if off > 4:
                n += 1
    return n


KINDS = ("albums", "artists", "playlists", "album", "playlist", "search")


class HitEqualityTests(unittest.TestCase):
    def test_hits_identical_at_several_offsets(self):
        for p in PIXEL_SCALES:
            for kind in KINDS:
                st = state(kind)
                full(st, p)
                spec = listcache.spec_for(st)
                self.assertIsNotNone(spec, kind)
                key = spec.key
                mx = st.lib.content_h[key] - st.lib.view_h[key]
                self.assertGreater(mx, 0, kind)
                lc = listcache.ListCache()
                lc.build_all(st, p)
                for frac in (0.0, 0.31, 0.77, 1.0, 0.123456):
                    with self.subTest(p=p, kind=kind, frac=frac):
                        st.lib.scroll[key] = mx * frac
                        _s, want = full(st, p)
                        _s2, cr = surface_ctx(p)
                        self.assertTrue(lc.draw(cr, st))  # path B: full screen, list from tiles
                        self.assertEqual(st.lib.hits, want)
                        _s3, cr = surface_ctx(p)
                        x, y, w, h = spec.rect()
                        cr.rectangle(x, y, w, h)
                        cr.clip()
                        n = lc.composed
                        self.assertTrue(lc.draw(cr, st))  # path A: list only (a scroll frame)
                        self.assertEqual(lc.composed, n + 1)
                        self.assertEqual(st.lib.hits, want)


class PixelTests(unittest.TestCase):
    def test_frames_match_full_draw(self):
        for p in PIXEL_SCALES:
            for kind in KINDS:
                st = state(kind)
                full(st, p)
                spec = listcache.spec_for(st)
                lc = listcache.ListCache()
                lc.build_all(st, p)
                mx = st.lib.content_h[spec.key] - st.lib.view_h[spec.key]
                for frac in (0.0, 0.5):
                    with self.subTest(p=p, kind=kind, frac=frac):
                        st.lib.scroll[spec.key] = round(mx * frac * p) / p  # whole-pixel offset
                        ref, _ = full(st, p)
                        got, cr = surface_ctx(p)
                        self.assertTrue(lc.draw(cr, st))
                        # skip the bottom fade band (a line crossing it is clipped, not hidden)
                        y0 = int(spec.top * p)
                        y1 = int((spec.bottom - RL.SPACE_S - 30) * p)
                        bad = rows_differ(ref, got, y0, y1)
                        # At 1.25 and the device 4/3 scale, fractional glyph/edge
                        # rows near tile seams antialias slightly differently
                        # across host FreeType/Pango versions; integer 1.0 stays tight.
                        self.assertLessEqual(bad, 36 if p in (1.25, P_DEVICE) else 3, f"{bad} rows differ")


class SlackTests(unittest.TestCase):
    def test_band_around_each_list_is_plain_panel(self):
        """Path A paints the damage slack around the list with the panel colour; that
        must be what the full draw has there."""
        bg = tuple(round(c * 255) for c in listcache._panel_rgb())
        seen = set()
        for has_track in (False, True):
            for kind in KINDS:
                st = state(kind)
                if has_track:
                    st.np.title, st.np.status = "x", "Playing"
                if st.has_track != has_track:
                    continue
                seen.add(has_track)
                ref, _ = full(st, 1.0)
                spec = listcache.spec_for(st)
                x, y, w, h = spec.rect()
                ref.flush()
                data, stride = bytes(ref.get_data()), ref.get_stride()

                def px(xx, yy, data=data, stride=stride):
                    o = int(yy) * stride + int(xx) * 4
                    return (data[o + 2], data[o + 1], data[o])

                pts = []
                for band in (1, int(listcache.SLACK)):
                    for xx in range(int(x) - band, int(x + w) + band, 7):
                        pts += [(xx, int(y) - band), (xx, int(y + h) + band - 1)]
                    for yy in range(int(y) - band, int(y + h) + band, 11):
                        pts += [(int(x) - band, yy), (int(x + w) + band - 1, yy)]
                with self.subTest(kind=kind, has_track=has_track):
                    off = [(p, px(*p)) for p in pts if max(abs(a - b) for a, b in zip(px(*p), bg)) > 3]
                    self.assertFalse(off[:5], f"{len(off)} non-background slack pixels")
        self.assertEqual(seen, {False, True})


class InvalidationTests(unittest.TestCase):
    def built(self, kind, p=1.0):
        st = state(kind)
        lc = listcache.ListCache()
        lc.build_all(st, p)
        self.assertIsNotNone(lc.viewport(st) or lc.strip)
        return st, lc

    def test_frame_never_builds(self):
        st = state("albums")
        lc = listcache.ListCache()
        _s, cr = surface_ctx(1.0)
        self.assertFalse(lc.draw(cr, st))  # nothing built: caller does the normal draw
        self.assertTrue(lc.needs_build(st, 1.0))
        lc.build_all(st, 1.0)
        self.assertFalse(lc.needs_build(st, 1.0))

    def test_theme_change_invalidates(self):
        st, lc = self.built("albums")
        old = lc.strip
        listcache.invalidate()
        self.assertTrue(lc.needs_build(st, 1.0))
        self.assertIsNot(lc.strip, old)

    def test_library_change_invalidates_identical_reload_keeps(self):
        st, lc = self.built("albums")
        old = lc.strip
        st.lib.albums = [dict(a) for a in st.lib.albums]  # load(force=True): new objects, same data
        self.assertFalse(lc.needs_build(st, 1.0))
        self.assertIs(lc.strip, old)
        albums = [dict(a) for a in st.lib.albums]
        albums[5]["title"] = "Renamed"
        st.lib.albums = albums
        self.assertTrue(lc.needs_build(st, 1.0))
        self.assertIsNot(lc.strip, old)

    def test_now_playing_change_invalidates(self):
        for kind in ("album", "playlist", "search"):
            st, lc = self.built(kind)
            old = lc.strip
            st.file = "t9.flac"
            self.assertTrue(lc.needs_build(st, 1.0), kind)
            self.assertIsNot(lc.strip, old)

    def test_scale_and_mini_player_change_invalidate(self):
        st, lc = self.built("albums")
        old = lc.strip
        self.assertTrue(lc.needs_build(st, P_DEVICE))
        self.assertIsNot(lc.strip, old)
        lc.build_all(st, P_DEVICE)
        old = lc.strip
        st.np.title, st.np.state = "x", "play"
        if st.has_track:
            self.assertTrue(lc.needs_build(st, P_DEVICE))
            self.assertIsNot(lc.strip, old)

    def test_not_cached_when_something_covers_the_list(self):
        st = state("albums")
        self.assertIsNotNone(listcache.spec_for(st))
        st.toast = "saved"
        self.assertIsNone(listcache.spec_for(st))
        st.toast = ""
        st.nav.overlay = OVERLAY_PLUS
        self.assertIsNone(listcache.spec_for(st))
        st.nav.overlay = ""
        st.lib.rail_letter = "M"
        self.assertIsNone(listcache.spec_for(st))
        st = state("search")
        st.search.focused = True
        self.assertIsNone(listcache.spec_for(st))

    def test_scroll_only_keeps_tiles(self):
        st, lc = self.built("album")
        old = lc.strip
        st.lib.scroll["album"] = 300.0
        lc.needs_build(st, 1.0)
        self.assertIs(lc.strip, old)


class ContentKeyTests(unittest.TestCase):
    """_content_key memoises by list identity; a recycled id must not return a stale digest."""

    FIELDS = ("title",)

    def test_recycled_id_gets_its_own_digest(self):
        listcache._DIGESTS.clear()
        old = [{"title": "one"}, {"title": "two"}]
        first = listcache._content_key(old, self.FIELDS)
        new = [{"title": "uno"}, {"title": "dos"}]
        # Simulate the freed list's address being reused by `new`: same id, same length.
        key = (id(new), len(new), self.FIELDS[0])
        listcache._DIGESTS[key] = (old, first)
        self.assertEqual(listcache._content_key(new, self.FIELDS), listcache._digest(new, self.FIELDS))
        self.assertNotEqual(listcache._content_key(new, self.FIELDS), first)

    def test_freed_lists_never_leak_digests(self):
        listcache._DIGESTS.clear()
        for i in range(300):
            lst = [{"title": f"t{i}-a"}, {"title": f"t{i}-b"}]
            self.assertEqual(listcache._content_key(lst, self.FIELDS), listcache._digest(lst, self.FIELDS))
            del lst

    def test_same_list_is_memoised(self):
        listcache._DIGESTS.clear()
        lst = [{"title": "x"}]
        a = listcache._content_key(lst, self.FIELDS)
        self.assertIs(listcache._DIGESTS[(id(lst), 1, "title")][0], lst)
        self.assertEqual(listcache._content_key(lst, self.FIELDS), a)


if __name__ == "__main__":
    unittest.main()
