# Compositor

Capstan's session runs on **sway** (capstan-sway 1.12 on capstan-wlroots 0.20.2), with the wlroots **pixman**
renderer at **scale 2**. Hyprland stays available as a fallback. Both sessions start the same user units
(`capstan-session.target`, player, widgets, shell, wallpaper) through `/usr/lib/capstan/capstan-session-start`, and
every Capstan program that needs the compositor goes through one helper, `capstan-compositor` (capstan-session).

## Why sway

On the panel (KMS only, no usable GPU path) the compositor's own work per frame decides how smooth the UI can
be. Measured on an NW-WM1AM2 with a full-screen opaque test client drawing 1:1 in panel pixels:

| | Hyprland 0.57, scale 1.6 | sway 1.12 pixman, scale 2 |
|---|---|---|
| full damage | 20 fps (50.6 ms/frame), ~300% CPU | 57 fps (17.4 ms), ~40% CPU |
| partial damage | 30 fps (33.8 ms), ~295% CPU | 59 fps (16.9 ms), ~30% CPU |

The real UI's library lists use a tiled scroll-strip cache (`listcache.py`, about 4-6 ms/frame on the A53 vs
85-130 ms before it), and with sway's pixman renderer using a quarter of the CPU there is headroom left for the
apps. Clients must mark their surfaces opaque: a non-opaque full-screen surface costs sway several times more.
Sway's config is small and static, and it needs no patched backend library (capstan-aquamarine is only needed by
the Hyprland fallback).

## Packages and units

| Package | Installs |
|---|---|
| capstan-wlroots | `libwlroots-0.20.so`: DRM + libinput backends, pixman and GLES2 renderers, GBM allocator, libseat; no Xwayland, Vulkan, libliftoff or color management (`provides`/`conflicts` `wlroots0.20`) |
| capstan-sway | `sway`, `swaymsg`: no swaybar, swaynag, tray, gdk-pixbuf or man pages (`provides`/`conflicts` `sway`) |
| capstan-session | `capstan-session.target`, `capstan-session-start`, `capstan-compositor` |
| capstan-session-sway | `capstan-sway.service`, `capstan-start-sway`, `/usr/share/capstan/sway/config` (default) |
| capstan-session-hyprland | `capstan-hyprland.service`, `capstan-start-hyprland`, `hyprland.lua` (optional) |

`capstan-sway.service` mirrors the Hyprland unit: `User=` the session user (image drop-in), `PAMName=login`,
`SupplementaryGroups=seat video input`, `AmbientCapabilities=CAP_SYS_ADMIN` (on Linux 6+ `capstan-start-sway` drops it with
`setpriv` before it execs sway, because seatd hands sway an already authenticated fd; boot-tested on the NW-WM1AM2, 6.18:
CapEff=0x0, splash handover 2.3 s with no gap, DPMS and input worked; set `CAPSTAN_KEEP_SYS_ADMIN=1`, in a unit
drop-in for the service, to keep it), `Restart=on-failure`, and
`Conflicts=capstan-hyprland.service` (and the other way round). `capstan-start-sway` points wlroots at the panel's
real DRM node (`WLR_DRM_DEVICES=$(readlink -f /run/capstan/panel-card)`: libseat only opens real `/dev/dri`
paths), sets `WLR_RENDERER` to pixman unless it is already set (so a unit drop-in can choose `gles2`) and
`WLR_BACKENDS=drm,libinput`, and logs to `~/.sway.log`. For GLES2, install
`50-capstan-gles.conf.example` as `/etc/systemd/system/capstan-sway.service.d/50-capstan-gles.conf` (`Environment=WLR_RENDERER=gles2`
only). Do not replace `ExecStart` with a separate script: `/usr/local/bin/capstan-start-sway-gles` used to exec sway
directly and left `CAP_SYS_ADMIN` in place.

The sway config (`/usr/share/capstan/sway/config`, the equivalent of `hyprland.lua` plus the player and shell
Lua hooks):

- `output * scale 2`, no adaptive sync, no borders, gaps or titlebars, cursor hidden (`seat * hide_cursor 1`),
  touch mapped to `DSI-1`;
- every window full screen (`for_window [app_id=".*"]`), plus explicit rules for `org.capstan.PlayerUI` and
  `org.capstan.Settings` as a backup to the apps' own full-screen request;
- media keys (`--locked`) go to MPRIS; Mod4+Return / q / Shift+e for a terminal, close, exit (USB keyboard);
- includes, in order: the theme (`~/.config/capstan/theme/current/sway.conf`), packaged drop-ins
  (`/usr/share/capstan/sway/config.d/*.conf`), local drop-ins (`~/.config/sway/config.d/*`); a missing include is
  silently skipped;
- `exec /usr/lib/capstan/capstan-session-start sway` starts the user units.

## Choosing the compositor

```
sudo capstan-sys session compositor hyprland   # or sway; takes effect at the next session start
capstan-sys session compositor                 # status: {"selected", "running", "installed"}
```

`capstan-sys session compositor` wraps `capstan-compositor session get|set`: `set` enables the chosen unit,
disables the other and records the choice in `/etc/capstan/compositor`. Nothing is restarted; reboot (or
`sudo systemctl start capstan-hyprland.service`, which stops the sway unit through `Conflicts=`) to switch now.
Hyprland needs `hyprland`, `hyprland-guiutils`, capstan-aquamarine and capstan-session-hyprland installed
(image/optional.packages). The image preset enables `capstan-sway.service`.

## capstan-compositor

```
capstan-compositor backend                     sway | hyprland (exit 1 if no compositor answers)
capstan-compositor outputs [--raw]             JSON list of outputs (normalised; --raw: the backend's own)
capstan-compositor dpms on|off [--output NAME] panel power through the compositor
capstan-compositor output-rescale              re-send each powered-on output's scale (sway;
                                               Hyprland: safe no-op). Does not write config files.
capstan-compositor reload                      re-read the compositor config (theme include, binds)
capstan-compositor notify [--ms N] TEXT        short on-screen notice (Hyprland; sway: notify-send if any, else exit 3)
capstan-compositor focused                     JSON of the focused window, or null
capstan-compositor windows                     JSON list of application windows
capstan-compositor hide (--focused | --id ID | --app-id APP)
                                               move a window off screen (sway: workspace capstan-hidden;
                                               Hyprland: special:capstan-hidden)
capstan-compositor show (--id ID | --app-id APP)
                                               bring a hidden window back to the current workspace
capstan-compositor wait [--timeout S]          wait until the compositor answers IPC
capstan-compositor env                         shell lines: export WAYLAND_DISPLAY=… SWAYSOCK=… (or
                                               HYPRLAND_INSTANCE_SIGNATURE=…)
capstan-compositor session [get]               JSON {"selected", "running", "installed"}
capstan-compositor session set sway|hyprland   choose the compositor for the next session start (root)
```

Options before the verb: `--backend sway|hyprland` (or `$CAPSTAN_COMPOSITOR`), `--user NAME|UID` (root only;
default the session user from `/etc/capstan/user.conf`), `--timeout S` (IPC timeout, default 2 s). Exit codes:
0 ok, 1 failed or no compositor, 2 usage, 3 not supported by this backend.

The backend is detected from `$SWAYSOCK`, then `$HYPRLAND_INSTANCE_SIGNATURE`, then the live sockets in the
session user's runtime dir (sway first), so root services (capstan-input, capstan-sys) and user apps use the
same call. Sway is spoken to directly over its IPC socket (no `swaymsg` process); Hyprland through `hyprctl`
(`$CAPSTAN_HYPRCTL` overrides the binary). Every call is bounded by the timeout.

Normalised output fields: `name`, `make`, `model`, `width`, `height` (current mode, panel pixels), `refresh_hz`,
`scale`, `transform` (Wayland enum 0-7), `logical_width`, `logical_height` (sway's `rect`), `x`, `y`, `focused`,
`active`, `dpms` (true = on). On the AM2 under sway: `DSI-1`, 720x1280, scale 2, logical 360x640.

Window fields: `id` (sway `con_id`, or the Hyprland address), `app_id` (Hyprland: class), `title`, `pid`,
`workspace`, `fullscreen`, `focused`, `hidden`.

### From Python

The helper is a single stdlib-only file and can be imported instead of spawning it:

```python
import importlib.machinery, importlib.util
loader = importlib.machinery.SourceFileLoader("capstan_compositor", "/usr/bin/capstan-compositor")
spec = importlib.util.spec_from_loader(loader.name, loader)
cc = importlib.util.module_from_spec(spec); loader.exec_module(cc)

b = cc.connect()            # Sway or Hyprland object, or None if no compositor answers
b.name                      # "sway" | "hyprland"
b.outputs()                 # normalised list (as `outputs`)
b.windows()                 # normalised list (as `windows`)
w = cc.find_window(b, focused=True)   # or win_id=..., app_id=...
b.hide(w["id"]); b.show(w["id"])
b.dpms(False); b.output_rescale(); b.reload()
```

`capstan-input` loads it this way (`CAPSTAN_COMPOSITOR_PY` overrides the path, for tests). For the home screen's
"hide the focused app" (today `hyprctl activewindow` + `movetoworkspacesilent special:capstan-hidden`), the
equivalent is `capstan-compositor hide --focused` / `show --app-id APP`, or `find_window` + `hide` in-process.

## Scale 2: what changes for the UI

| | Hyprland (before) | sway (now) |
|---|---|---|
| compositor scale | 1.6 | 2 |
| logical panel | 450 x 800 | 360 x 640 |
| `metrics.json` `scale_logical` (dp → logical) | 1.0888 | 0.871 |
| UI `ui_scale` (`width_logical / 720`) | 0.625 | 0.5 |

- Everything sized through `ui_scale` or `metrics.json` keeps its physical size (same panel pixels).
- Sizes written as fixed logical px, and font sizes in points, come out **1.25x larger** on the panel
  (2 / 1.6). capstan-osk now derives its height and label size from `compositor_scale` (208 logical / 11 pt at 2,
  as 260 / 14 at 1.6), and foot's font is 9 pt (the old 11 pt look).
- Constants that assumed the 450-px panel no longer hold. Examples in ui/: the OSD's `CARD_MAX_W = 400`
  ("always narrower than the 450 logical panel") is wider than the 360-px panel; layout comments and docstrings
  that say 450x800.
- The `theme.py` fallback panel (`compositor_scale: 1.6`) should become 2 so the UI agrees with
  `capstan-theme`'s fallback when `metrics.json` is missing.
- `capstan-theme` reads the scale and logical size from the live compositor through this helper (sway or
  Hyprland), so `current/metrics.json` reports 360x640 under sway.

The boot splash draws straight to DRM before any compositor starts and is not affected.
