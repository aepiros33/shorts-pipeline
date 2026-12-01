"""Reusable overlay layout presets for karina/template/build.py (V3.5).

Set cutlist.overlay_layout to one of the preset names. Per-field cutlist keys
(headline_size, headline_cy, headline_lh, headline_stroke, watermark_x,
watermark_y, watermark_size, headline_vignette_h) still override the preset.

Presets
-------
face_safe (default in V3.5)
    Banner placed in the top safe margin (cy=236, ink ≈ Y 164–308, 8.5%–16%)
    so vertical close-ups do not cover faces. Watermark sits at (80, 105)
    (5.5% from top — below Shorts top UI and cleanly above the banner).
default
    Alias of face_safe in V3.5.
classic
    Legacy lower/larger layout (cy=340, size 80, line-height 1.18, wm at 80,145).
"""
from __future__ import annotations

_FACE_SAFE_PRESET = {
    "headline_size": 68,
    "headline_lh": 1.05,
    "headline_stroke": 7,
    "headline_cy": 236,        # 2-line ink ≈ Y 164–308 (8.5%–16% of 1920)
    "wm_x": 80,
    "wm_y": 105,               # 5.5% from top: clear of Shorts top bar and above banner
    "wm_size": 28,
    "wm_fill": (255, 255, 255, 105),
    "vignette_h": 300,
}

OVERLAY_LAYOUTS = {
    "default": dict(_FACE_SAFE_PRESET),
    "face_safe": dict(_FACE_SAFE_PRESET),
    "classic": {
        "headline_size": 80,
        "headline_lh": 1.18,
        "headline_stroke": 8,
        "headline_cy": 340,
        "wm_x": 80,
        "wm_y": 145,
        "wm_size": 30,
        "wm_fill": (255, 255, 255, 97),
        "vignette_h": 340,
    },
}

# Validator soft ranges used by tools/validate_reel_v3.py
OVERLAY_LAYOUT_GATES = {
    "default": {
        "banner_y": (180, 450),
        "banner_font_size": (60, 88),
        "wm_x": (40, 140),
        "wm_y": (30, 175),
    },
    "face_safe": {
        "banner_y": (180, 290),
        "banner_font_size": (60, 78),
        "wm_x": (40, 140),
        "wm_y": (30, 150),
    },
    "classic": {
        "banner_y": (230, 450),
        "banner_font_size": (72, 88),
        "wm_x": (60, 120),
        "wm_y": (120, 175),
    },
}

_CUTLIST_OVERRIDES = (
    ("headline_size", "headline_size"),
    ("headline_cy", "headline_cy"),
    ("headline_lh", "headline_lh"),
    ("headline_stroke", "headline_stroke"),
    ("wm_x", "watermark_x"),
    ("wm_y", "watermark_y"),
    ("wm_size", "watermark_size"),
    ("vignette_h", "headline_vignette_h"),
)


def resolve_overlay(cl: dict | None) -> dict:
    """Return a resolved overlay dict (preset + optional cutlist overrides)."""
    cl = cl or {}
    name = cl.get("overlay_layout") or "default"
    if name not in OVERLAY_LAYOUTS:
        raise ValueError(
            f"Unknown overlay_layout '{name}'. Known: {', '.join(OVERLAY_LAYOUTS)}"
        )
    out = dict(OVERLAY_LAYOUTS[name])
    out["name"] = name
    for dst, src in _CUTLIST_OVERRIDES:
        if cl.get(src) is not None:
            out[dst] = cl[src]
    return out
