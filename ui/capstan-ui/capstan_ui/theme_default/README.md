# Modern (bundled fallback keys)

Pure black, thin Inter type, no boxes: the cover art and the music do the work, with a muted gold only for small accents. Modern is the default Capstan theme.

This directory is only the keys-only fallback `capstan_ui.theme` reads last: Modern's palette (`colors.toml`) and Modern's values for the theme.toml keys the earlier bundled default carried. It ships no fonts, icons or wallpapers; the full theme is the `capstan-theme-modern` package. Modern's own extras (`[look]`, `[modes]`, `[layout]` home / settings_style / player_navbar / type_bump / text_size, `[fonts]` family and weights, `[capstan]` tile keys) are left out so they never leak into a theme that omits them.

See THEMES.md (shipped with capstan-theme, or `docs/THEMES.md` in the Capstan repo) for the app contract, keys and how to switch themes (`capstan-theme set modern`).
