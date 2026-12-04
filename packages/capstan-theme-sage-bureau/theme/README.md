# Sage bureau

Capstan theme: art deco homage. Khaki paper (#e4dac0), olive-brown text (#352f20), one sage accent (#38634f), IBM Plex Sans,
full-width home (the 0.8.0 Modern template).

- Self-contained: no `inherits`; palette, fonts, icons, wallpapers, badge and splash art are all in this folder.
- Wallpapers (`[wallpaper] options`, picker order): Record shop (default), Music hall, Broadcast tower, Avenue at dusk, River skyline.
  Settings > Wallpaper picks one; `file` names the default too, so UIs without the picker show Record shop.
- Badge: broadcast mast (`seal/seal.png` 512 px + `seal.svg`); `[look] seal` draws it on About only (and in the boot splash art); never on the Home or the lock screen.
- Boot splash art: `splash/splash-sage-bureau.png` (720x1280: badge, Capstan wordmark, progress track over Record shop). Wiring it
  into capstan-splash is a separate change.
- Fonts: IBM Plex Sans Light/Regular/Medium, the unmodified upstream static TTFs (OFL 1.1, fonts/OFL.txt). Mono: system DejaVu Sans Mono.
- Icons: Capstan's CC0 glyph set (same shapes as Modern), recoloured to this palette.
- Wallpapers: original paintings made for Capstan (CC0): generated with an image model from written briefs (no stock, no tracing, no copied artwork), then hand-picked, recomposed and colour-matched to the theme paper. 720x1280 portrait PNGs.
