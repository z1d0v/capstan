"""Named text sizes and the design-px type scale table (small / medium, plus
the pads offset). Pure data and arithmetic: theme reads it to resolve a
theme's sizes, typography re-exports it; this module imports neither."""
from __future__ import annotations

TEXT_SIZES = ("small", "medium")
# Base role sizes (design px) for each named text size, before the pads bump.
TYPE_SCALE_TABLE = {
    "small":  {"caption": 16, "body": 20, "title": 24, "display": 64},
    "medium": {"caption": 16, "body": 26, "title": 30, "display": 64},
}
DEFAULT_TYPE_SCALE = dict(TYPE_SCALE_TABLE["small"])
TYPE_ROLES = tuple(DEFAULT_TYPE_SCALE)
# Applied when text_size is set and control_style is "pads" (today's type_offset=4).
PAD_TYPE_OFFSET = 4


def implied_type_offset(control_style: str | None) -> int:
    """+4 on pad themes, 0 on toggle themes. Matches shipped type_offset."""
    return PAD_TYPE_OFFSET if str(control_style or "").lower() == "pads" else 0


def resolved_type_sizes(text_size: str, control_style: str | None = None) -> dict[str, int]:
    """Effective design-px sizes for a named text_size + control style."""
    name = str(text_size).strip().lower()
    if name not in TYPE_SCALE_TABLE:
        raise ValueError(f"unknown text_size {text_size!r} (use {', '.join(TEXT_SIZES)})")
    off = implied_type_offset(control_style)
    return {role: int(size) + off for role, size in TYPE_SCALE_TABLE[name].items()}


def nearest_text_size(effective_body: int, control_style: str | None = None) -> str:
    """Pick small or medium whose resolved body is closest to effective_body."""
    best, best_d = "small", None
    for name in TEXT_SIZES:
        body = resolved_type_sizes(name, control_style)["body"]
        d = abs(int(effective_body) - body)
        if best_d is None or d < best_d:
            best, best_d = name, d
    return best
