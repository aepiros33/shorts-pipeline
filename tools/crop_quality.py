#!/usr/bin/env python3
"""V3.5 crop / upscale quality helpers.

Full-bleed 9:16 output is 1080px wide.
- Hard FAIL threshold: upscale > 2.0x (crop_w < 540px for 1080-wide output).
  This leaves realistic margin on 1920x1080 broadcasts (full-height 9:16 is 607.5px)
  for avoiding bottom tickers (ymax) or subtle push-in zooms without forcing letterbox.
- Soft WARN threshold: upscale > 1.8x (crop_w < 600px for 1080-wide output).
- A tight crop from a 4K (2160p) source is legal as long as actual upscale <= 2.0x.

`scaled_crop_w_1080p = crop_w * (1080 / source_height)` is recorded so
a 1080p-equivalent width can be logged; it is not the fail test.
"""
from __future__ import annotations

import json
import os
import subprocess

OUTPUT_W = 1080
OUTPUT_H = 1920
MAX_UPSCALE = 2.0
WARN_UPSCALE = 1.8
MIN_CROP_W_AT_1080 = 540  # 1080 / 2.0
WARN_CROP_W_AT_1080 = 600  # 1080 / 1.8

LETTERBOX_ASPECT = {
    "4:5": (4, 5),
    "4x5": (4, 5),
    "letterbox_4x5": (4, 5),
    "16:9": (16, 9),
    "16x9": (16, 9),
    "letterbox_16x9": (16, 9),
}


class CropQualityError(Exception):
    """Raised when a crop would upscale more than MAX_UPSCALE."""


def upscale_factor(crop_w, dest_w: float = OUTPUT_W) -> float:
    crop_w = float(crop_w or 0)
    dest_w = float(dest_w or OUTPUT_W)
    if crop_w <= 0:
        return float("inf")
    return dest_w / crop_w


def is_excessive_upscale(crop_w, dest_w: float = OUTPUT_W, max_upscale: float = MAX_UPSCALE) -> bool:
    crop_w = float(crop_w or 0)
    dest_w = float(dest_w or OUTPUT_W)
    return crop_w * max_upscale < dest_w - 1e-6


def is_warn_upscale(crop_w, dest_w: float = OUTPUT_W, warn_upscale: float = WARN_UPSCALE) -> bool:
    crop_w = float(crop_w or 0)
    dest_w = float(dest_w or OUTPUT_W)
    return crop_w * warn_upscale < dest_w - 1e-6


def scaled_crop_w_1080p(crop_w, source_height) -> float | None:
    if crop_w is None:
        return None
    if not source_height:
        return float(crop_w)
    return float(crop_w) * (1080.0 / float(source_height))


def letterbox_dest(kind: str, out_w: int = OUTPUT_W, out_h: int = OUTPUT_H) -> tuple[int, int, int, int]:
    """Centered dest rectangle (dx, dy, dw, dh) for a 4:5 or 16:9 frame in 9:16."""
    if kind not in LETTERBOX_ASPECT:
        raise ValueError(f"unknown letterbox kind: {kind}")
    aw, ah = LETTERBOX_ASPECT[kind]
    dw = out_w
    dh = int(round(out_w * ah / aw))
    if dh > out_h:
        dh = out_h
        dw = int(round(out_h * aw / ah))
    dx = (out_w - dw) // 2
    dy = (out_h - dh) // 2
    return dx, dy, dw, dh


def normalize_letterbox(value) -> str | None:
    if not value:
        return None
    if value in ("4:5", "4x5", "letterbox_4x5"):
        return "4:5"
    if value in ("16:9", "16x9", "letterbox_16x9"):
        return "16:9"
    return None


def probe_video_info(path: str) -> dict | None:
    """Return width, height, fps for a local video, or None."""
    if not path or not os.path.isfile(path):
        return None
    try:
        raw = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height,r_frame_rate",
                "-of", "json", path,
            ],
            capture_output=True, text=True, check=True,
        ).stdout
        st = json.loads(raw)["streams"][0]
        fps = None
        rate = st.get("r_frame_rate") or ""
        if rate and rate != "0/0" and "/" in str(rate):
            n, d = str(rate).split("/", 1)
            den = float(d)
            fps = float(n) / den if den else None
        elif rate:
            fps = float(rate)
        return {"width": int(st["width"]), "height": int(st["height"]), "fps": fps}
    except (subprocess.CalledProcessError, KeyError, ValueError, json.JSONDecodeError, IndexError, ZeroDivisionError):
        return None


def probe_video_size(path: str) -> tuple[int, int] | None:
    info = probe_video_info(path)
    if not info:
        return None
    return int(info["width"]), int(info["height"])


def resolve_path(name: str | None, roots: list[str]) -> str | None:
    if not name:
        return None
    if os.path.isabs(name) and os.path.isfile(name):
        return name
    for root in roots:
        if not root:
            continue
        p = os.path.join(root, name)
        if os.path.isfile(p):
            return os.path.abspath(p)
    return None


def load_crop_frames(json_path: str) -> list[dict]:
    """Load per-frame crop records from a facecrop / lock-track sidecar."""
    if not json_path or not os.path.isfile(json_path):
        return []
    try:
        data = json.load(open(json_path, encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    frames = []
    if isinstance(data, dict):
        raw = data.get("crops") or data.get("frames") or []
        meta = {k: data.get(k) for k in ("src", "source", "source_width", "source_height", "mode") if k in data}
    elif isinstance(data, list):
        raw, meta = data, {}
    else:
        return []
    for item in raw:
        f = None
        if isinstance(item, (list, tuple)) and len(item) >= 4:
            x, y, w, h = item[:4]
        elif isinstance(item, dict):
            f = item.get("f")
            if "crop" in item and isinstance(item["crop"], (list, tuple)) and len(item["crop"]) >= 4:
                x, y, w, h = item["crop"][:4]
            else:
                w = item.get("w", item.get("width", item.get("cw")))
                h = item.get("h", item.get("height", item.get("ch")))
                x = item.get("x", 0)
                y = item.get("y", 0)
        else:
            continue
        if w is None:
            continue
        rec = {"x": int(x or 0), "y": int(y or 0), "w": int(w), "h": int(h or 0), "f": f}
        rec.update({k: v for k, v in meta.items() if v is not None})
        frames.append(rec)
    return frames


def _dummy_fullbleed_crop(crop, out_w: int = OUTPUT_W, out_h: int = OUTPUT_H) -> bool:
    """True when cutlist crop is already the output canvas (pre-tracked 9:16 clip)."""
    if not crop or len(crop) < 4:
        return False
    x, y, w, h = crop[:4]
    return int(x) == 0 and int(y) == 0 and (
        (int(w) == OUTPUT_W and int(h) == OUTPUT_H)
        or (int(w) == int(out_w) and int(h) == int(out_h))
    )


def dest_width_for_cut(cut: dict, out_w: int = OUTPUT_W, out_h: int = OUTPUT_H) -> int:
    kind = normalize_letterbox(cut.get("letterbox") or cut.get("fit"))
    dest = cut.get("dest")
    if dest and len(dest) >= 4:
        return int(dest[2])
    if kind:
        return letterbox_dest(kind, out_w, out_h)[2]
    return int(out_w)


def inspect_cut(cut: dict, roots: list[str], out_w: int = OUTPUT_W, out_h: int = OUTPUT_H) -> dict:
    """Return crop/source facts for one cut (min width across tracked frames)."""
    n = cut.get("n") or cut.get("id") or ""
    src_name = cut.get("src_file") or cut.get("file") or cut.get("source") or ""
    local_name = cut.get("local") or ""
    src_path = resolve_path(src_name, roots) or resolve_path(local_name, roots)
    local_path = resolve_path(local_name, roots)

    sidecar = None
    for candidate in (
        (local_path + ".json") if local_path else None,
        (src_path + ".json") if src_path else None,
        resolve_path(local_name + ".json", roots) if local_name else None,
        resolve_path(os.path.basename(local_name) + ".json", roots) if local_name else None,
    ):
        if candidate and os.path.isfile(candidate):
            sidecar = candidate
            break

    frames = load_crop_frames(sidecar) if sidecar else []
    source_w = source_h = source_fps = None
    info = probe_video_info(src_path) if src_path else None
    if info:
        source_w, source_h, source_fps = info["width"], info["height"], info.get("fps")
    if frames and frames[0].get("source_width") and frames[0].get("source_height"):
        source_w = int(frames[0]["source_width"])
        source_h = int(frames[0]["source_height"])
    if frames and frames[0].get("source_fps") and source_fps is None:
        source_fps = frames[0]["source_fps"]

    crop = cut.get("crop")
    dest_w = dest_width_for_cut(cut, out_w, out_h)
    widths = []
    if frames:
        widths = [f["w"] for f in frames if f.get("w")]
    elif crop and not _dummy_fullbleed_crop(crop, out_w, out_h):
        widths = [int(crop[2])]
    elif source_w:
        # Already-9:16 / dummy full-bleed clip: no extra zoom beyond dest/source.
        widths = [int(source_w)]

    min_w = min(widths) if widths else None
    max_w = max(widths) if widths else None
    up = upscale_factor(min_w, dest_w) if min_w else None
    eq = scaled_crop_w_1080p(min_w, source_h) if min_w is not None else None
    return {
        "n": n,
        "source": src_name or local_name,
        "source_path": src_path,
        "source_width": source_w,
        "source_height": source_h,
        "source_fps": source_fps,
        "crop_width": min_w,
        "crop_width_max": max_w,
        "crop_frames": len(frames),
        "crop_json": sidecar,
        "dest_width": dest_w,
        "upscale": None if up is None else round(up, 4),
        "scaled_crop_w_1080p": None if eq is None else round(eq, 2),
        "excessive": bool(min_w is not None and is_excessive_upscale(min_w, dest_w)),
        "letterbox": normalize_letterbox(cut.get("letterbox") or cut.get("fit")),
    }


def inspect_cuts(cuts: list[dict], roots: list[str], out_w: int = OUTPUT_W, out_h: int = OUTPUT_H) -> list[dict]:
    return [inspect_cut(c, roots, out_w=out_w, out_h=out_h) for c in cuts]


def fail_message(rec: dict) -> str:
    eq = rec.get("scaled_crop_w_1080p")
    eq_s = f"{eq:.0f}" if isinstance(eq, (int, float)) else "?"
    return (
        f"cut {rec.get('n')}: crop width {rec.get('crop_width')}px "
        f"(1080p-equivalent {eq_s}px, source_height={rec.get('source_height')}) "
        f"upscaled {rec.get('upscale')}x to dest {rec.get('dest_width')}px "
        f"(limit {MAX_UPSCALE}x, min crop {MIN_CROP_W_AT_1080}px at 1080p / 1080-wide output). "
        f"Replace with a 4K official 9:16 fancam or 4K broadcast, or use letterbox 4:5/16:9 "
        f"with a dark blurred fill instead of a tight full-bleed crop."
    )


def assert_cuts_ok(cuts: list[dict], roots: list[str], out_w: int = OUTPUT_W, out_h: int = OUTPUT_H) -> list[dict]:
    recs = inspect_cuts(cuts, roots, out_w=out_w, out_h=out_h)
    bad = [r for r in recs if r.get("excessive")]
    if bad:
        lines = [fail_message(r) for r in bad]
        raise CropQualityError("V3.4 crop guard failed:\n  - " + "\n  - ".join(lines))
    return recs


def source_heights_map(recs: list[dict]) -> dict:
    out = {}
    for r in recs:
        key = r.get("source") or r.get("source_path")
        if not key:
            continue
        if r.get("source_height"):
            rec = {
                "width": r.get("source_width"),
                "height": r.get("source_height"),
            }
            if r.get("source_fps") is not None:
                rec["fps"] = r.get("source_fps")
            out[key] = rec
    return out
