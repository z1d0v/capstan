"""A fake clock and controller for the overscroll and pull-to-refresh tests."""
from __future__ import annotations

from capstan_player_ui import render_library as RL
from capstan_player_ui.gestures import Controller

from testsupport.listcache import full, state


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeApi:
    def __init__(self):
        self.rescans = 0
        self.reply = "started"

    def rescan(self, on_reply=None):
        self.rescans += 1
        if on_reply:
            on_reply(self.reply)

    def library_albums(self):
        return {"albums": []}

    def library_artists(self):
        return {"artists": []}

    def playlists(self):
        return []


def ctl(kind):
    st = state(kind)
    full(st, 1.0)   # sets content_h / view_h like a real frame
    api = FakeApi()
    ctl = Controller(st, api, toast=lambda m: None)
    clk = Clock()
    ctl._kin.clock = clk
    return st, ctl, api, clk


def pull(ctl, clk, dy, x=360.0, y0=None, release=True, pause=True):
    y0 = RL.CONTENT_TOP + 120 if y0 is None else y0
    ctl.press(x, y0)
    steps = 12
    for i in range(1, steps + 1):
        clk.t += 0.016
        ctl.move(x, y0 + dy * i / steps)
    if not release:
        return None
    if pause:
        clk.t += 0.2
    return ctl.release(x, y0 + dy)


def settle(ctl, clk, ms=600):
    for _ in range(int(ms / 16)):
        clk.t += 0.016
        ctl.advance(clk.t)
