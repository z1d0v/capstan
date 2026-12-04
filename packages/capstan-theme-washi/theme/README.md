# Washi

Capstan theme: homage to Japan. Washi paper (#f5f0e8), sumi ink (#1c1a17), one crimson accent (#b3302a), Zen Kaku Gothic New
with Shippori Mincho titles, full-width home (the 0.8.0 Modern template).

- Self-contained: no `inherits`; palette, fonts, icons, wallpapers, seal and splash art are all in this folder.
- Wallpapers (`[wallpaper] options`, picker order): Spring Fuji (default), Taikan, Hokusai, Tohaku, Koto.
  Settings > Wallpaper picks one; `file` names the default too, so UIs without the picker show Spring Fuji. Names are Latin within the font subset
  used for labels ("Tohaku", no macron).
- Seal: katakana キャプスタン hanko (`seal/seal.png` 512 px + `seal.svg`); `[look] seal` draws it on About only
  (and in the boot splash art); never on the Home or the lock screen.
- Boot splash art: `splash/splash-washi.png` (720x1280: seal, Capstan wordmark, progress track over Spring Fuji). Wiring it into
  capstan-splash is a separate change.
- Fonts: Zen Kaku Gothic New Light/Regular/Medium and Shippori Mincho Regular/Medium, the unmodified upstream TTFs from
  github.com/google/fonts (ofl/zenkakugothicnew, ofl/shipporimincho), full character sets (OFL 1.1, fonts/OFL-*.txt).
  Mono: system DejaVu Sans Mono.
- Icons: Capstan's CC0 glyph set (same shapes as Modern), recoloured to this palette.
- Wallpapers: original paintings made for Capstan (CC0): generated with an image model from written briefs (no stock, no tracing, no copied artwork), then hand-picked, recomposed and colour-matched to the theme paper. 720x1280 portrait PNGs. The Hokusai, Tohaku and Taikan pieces are original compositions in the spirit of those painters, not copies.
