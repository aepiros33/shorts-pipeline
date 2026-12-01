#!/usr/bin/env python3
"""V3.5 output delivery helpers: resolution/fps policy, bitrate/size, meta fields.

Default output is 1080x1920 @ 30fps.
V3.5 quality-first policy:
  - Keep 2160x3840 when 4K vertical (9:16) fancam sources cover >= 50% of the
    visual timeline (so a short 1.2s 1080p hook does not downgrade a 4K body).
  - Keep 60fps when 60fps sources cover >= 50% of the visual timeline (so a
    short 30fps hook/B-roll does not downgrade a 60fps fancam body).
  - Final encode is single-pass libx264 -preset slow -crf 17 -pix_fmt yuv420p
    (no forced minrate padding or lossy post-render re-encode).
  - ensure_delivery() is retained for backward compatibility as a non-destructive
    no-op unless allow_reencode=True is explicitly requested.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile

# Delivery floors / targets (V3.5: hard floor is genuine corruption only; rest are WARN)
MIN_FILE_MB = 3.0
WARN_FILE_MB = 10.0
TARGET_SIZE_LO_MB = 15.0
TARGET_SIZE_HI_MB = 55.0
TARGET_SIZE_REF_SEC = 19.0
TRACK3_MIN_MBPS = 5.0
TRACK3_REC_MBPS = 12.0
TRACK3_MAX_MBPS_1080 = 22.0
FALLBACK_BITRATE_1080 = "14M"
FINAL_CRF = 17
UNSHARP = "unsharp=5:5:0.7:5:5:0.0"

OUTPUT_1080 = (1080, 1920)
OUTPUT_4K = (2160, 3840)
DEFAULT_FPS = 30
FANCAM_FPS = 60

QUALITY_FIELDS = (
    "video_bitrate_mbps",
    "file_size_mb",
    "min_crop_width_px",
    "max_zoom_factor",
)

_ASPECT_9X16 = 9.0 / 16.0


def is_4k_vertical(width, height) -> bool:
    """True for a 4K (short side >= 2160) portrait 9:16 fancam."""
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        return False
    if w <= 0 or h <= 0 or h <= w:
        return False
    if min(w, h) < 2160:
        return False
    return abs((w / h) - _ASPECT_9X16) <= 0.05


def is_60fps(fps) -> bool:
    try:
        f = float(fps)
    except (TypeError, ValueError):
        return False
    return 59.0 <= f <= 61.0


def is_30fps(fps) -> bool:
    try:
        f = float(fps)
    except (TypeError, ValueError):
        return False
    return 29.0 <= f <= 31.0


def pixel_scale(width=1080, height=1920) -> float:
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        return 1.0
    if w <= 0 or h <= 0:
        return 1.0
    return (w * h) / float(OUTPUT_1080[0] * OUTPUT_1080[1])


def size_targets(duration_sec, width=1080, height=1920) -> tuple[float, float]:
    """WARN band (lo, hi) in MB, scaled by duration / 19s and pixel count."""
    try:
        dur = float(duration_sec)
    except (TypeError, ValueError):
        dur = TARGET_SIZE_REF_SEC
    if dur <= 0:
        dur = TARGET_SIZE_REF_SEC
    scale = (dur / TARGET_SIZE_REF_SEC) * pixel_scale(width, height)
    return TARGET_SIZE_LO_MB * scale, TARGET_SIZE_HI_MB * scale


def min_crop_floor_px(dest_w: int = 1080, max_upscale: float = 2.0) -> float:
    return float(dest_w) / float(max_upscale)


def parse_fps(rate) -> float | None:
    if rate is None or rate == "0/0":
        return None
    if isinstance(rate, (int, float)):
        return float(rate)
    s = str(rate)
    if "/" in s:
        n, d = s.split("/", 1)
        try:
            den = float(d)
            return float(n) / den if den else None
        except ValueError:
            return None
    try:
        return float(s)
    except ValueError:
        return None


def probe_output(path: str) -> dict:
    """ffprobe width/height/fps/duration/bitrate plus file size in MB."""
    out = {
        "width": None,
        "height": None,
        "fps": None,
        "duration_sec": None,
        "video_bitrate_mbps": None,
        "file_size_mb": None,
        "path": path,
    }
    if not path or not os.path.isfile(path):
        return out
    out["file_size_mb"] = os.path.getsize(path) / (1024.0 * 1024.0)
    try:
        raw = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height,r_frame_rate,bit_rate",
                "-show_entries", "format=duration,size,bit_rate",
                "-of", "json", path,
            ],
            capture_output=True, text=True, check=True,
        ).stdout
        data = json.loads(raw)
    except (subprocess.CalledProcessError, json.JSONDecodeError, OSError):
        return out
    st = (data.get("streams") or [{}])[0]
    fmt = data.get("format") or {}
    try:
        out["width"] = int(st["width"])
        out["height"] = int(st["height"])
    except (KeyError, TypeError, ValueError):
        pass
    out["fps"] = parse_fps(st.get("r_frame_rate"))
    try:
        out["duration_sec"] = float(fmt.get("duration"))
    except (TypeError, ValueError):
        out["duration_sec"] = None
    vbr = _bitrate_bps(st.get("bit_rate"))
    fbr = _bitrate_bps(fmt.get("bit_rate"))
    dur = out["duration_sec"]
    size_b = os.path.getsize(path)
    if vbr:
        out["video_bitrate_mbps"] = vbr / 1_000_000.0
    elif fbr and dur:
        # format bitrate includes audio (~192k); subtract a conservative 0.2 Mbps
        out["video_bitrate_mbps"] = max(0.0, (fbr / 1_000_000.0) - 0.2)
    elif dur and dur > 0:
        out["video_bitrate_mbps"] = max(0.0, (size_b * 8.0 / dur) / 1_000_000.0 - 0.2)
    return out


def _bitrate_bps(value) -> float | None:
    if value in (None, "", "N/A"):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def probe_sources_for_cuts(cuts: list[dict], roots: list[str]) -> list[dict]:
    """Probe visual source files referenced by a cutlist (width/height/fps + total cut duration)."""
    from crop_quality import resolve_path  # local import: keep this module import-light

    by_path: dict[str, dict] = {}
    order: list[str] = []
    for cut in cuts or []:
        src_name = cut.get("src_file") or cut.get("file") or cut.get("source") or ""
        local_name = cut.get("local") or ""
        path = resolve_path(src_name, roots) or resolve_path(local_name, roots)
        if not path:
            continue
        out = cut.get("out") or []
        dur = max(0.0, float(out[1]) - float(out[0])) if len(out) >= 2 else float(cut.get("dur") or 0.0)
        if path not in by_path:
            info = probe_output(path)
            by_path[path] = {
                "path": path,
                "name": src_name or local_name,
                "width": info.get("width"),
                "height": info.get("height"),
                "fps": info.get("fps"),
                "duration_sec": dur,
            }
            order.append(path)
        else:
            by_path[path]["duration_sec"] += dur
    return [by_path[p] for p in order]


def _majority_match(items: list[dict], predicate) -> bool:
    """True when matching items cover >= 50% of duration (or strict majority of items if no durations)."""
    if not items:
        return False
    has_dur = any(float(s.get("duration_sec") or 0.0) > 0 for s in items)
    if has_dur:
        total = sum(max(0.0, float(s.get("duration_sec") or 0.0)) for s in items)
        matched = sum(max(0.0, float(s.get("duration_sec") or 0.0)) for s in items if predicate(s))
        return total > 0 and (matched / total) >= 0.5
    matched_n = sum(1 for s in items if predicate(s))
    return matched_n > (len(items) / 2.0)


def choose_output(sources: list[dict], preview: bool = False) -> tuple[int, int, int, str]:
    """Return (width, height, fps, reason) for the final render (V3.5 majority-body rule)."""
    if preview:
        return 540, 960, DEFAULT_FPS, "preview540"
    usable = [s for s in (sources or []) if s.get("width") and s.get("height")]
    if not usable:
        return OUTPUT_1080[0], OUTPUT_1080[1], DEFAULT_FPS, "default (no probed sources)"
    keep_4k = _majority_match(usable, lambda s: is_4k_vertical(s.get("width"), s.get("height")))
    fps_items = [s for s in usable if s.get("fps")]
    keep_60 = _majority_match(fps_items, lambda s: is_60fps(s.get("fps")))
    w, h = OUTPUT_4K if keep_4k else OUTPUT_1080
    fps = FANCAM_FPS if keep_60 else DEFAULT_FPS
    why = []
    why.append("4K vertical fancam majority" if keep_4k else "1080x1920 default")
    why.append("60fps fancam majority" if keep_60 else "30fps default")
    return w, h, fps, "; ".join(why)


def source_list_from_meta(meta: dict) -> list[dict]:
    """Collect source width/height/fps from meta.source_heights or meta.crops."""
    out: list[dict] = []
    sources = meta.get("source_heights") or {}
    if isinstance(sources, dict):
        for name, val in sources.items():
            if isinstance(val, dict):
                out.append({
                    "name": name,
                    "width": val.get("width"),
                    "height": val.get("height"),
                    "fps": val.get("fps"),
                })
            elif val:
                out.append({"name": name, "height": val, "width": None, "fps": None})
    if not out:
        for rec in meta.get("crops") or []:
            if rec.get("source_width") or rec.get("source_height"):
                out.append({
                    "name": rec.get("source") or rec.get("n"),
                    "width": rec.get("source_width"),
                    "height": rec.get("source_height"),
                    "fps": rec.get("source_fps"),
                })
    return out


def check_output_spec(width, height, fps, sources: list[dict] | None = None) -> tuple[list[str], list[str]]:
    """Errors/warnings for the V3.4 output resolution & fps rule."""
    errors: list[str] = []
    warnings: list[str] = []
    sources = sources or []
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        errors.append(f"Resolution mismatch: {width}x{height} (expected 1080x1920, or 2160x3840 when source is a 4K vertical 9:16 fancam)")
        w = h = None
    else:
        if (w, h) == OUTPUT_1080:
            pass
        elif (w, h) == OUTPUT_4K:
            usable = [s for s in sources if s.get("width") and s.get("height")]
            if not usable or not any(is_4k_vertical(s.get("width"), s.get("height")) for s in usable):
                errors.append(
                    "[V3.5] 2160x3840 requires at least one 4K vertical (9:16) fancam source. "
                    "Default output is 1080x1920."
                )
        else:
            errors.append(
                f"Resolution mismatch: {w}x{h} (expected 1080x1920, or 2160x3840 when source includes a 4K vertical 9:16 fancam)"
            )
    try:
        f = float(fps)
    except (TypeError, ValueError):
        errors.append(f"FPS must be 30 (or 60 when source includes a 60fps fancam), got {fps}")
        return errors, warnings
    if is_30fps(f):
        return errors, warnings
    if is_60fps(f):
        fps_vals = [s.get("fps") for s in sources if s.get("fps") is not None]
        if not fps_vals or not any(is_60fps(v) for v in fps_vals):
            errors.append(
                "[V3.5] 60fps requires at least one 60fps source. Default output is 30fps."
            )
        return errors, warnings
    errors.append(f"FPS must be 30 (or 60 when source includes a 60fps fancam), got {fps}")
    return errors, warnings


def vbv_for(width: int, height: int) -> tuple[str, str, str]:
    """(minrate, maxrate, bufsize) for a Track 3 constrained-CRF encode."""
    scale = max(1.0, pixel_scale(width, height))
    minrate = f"{int(round(TRACK3_REC_MBPS * scale))}M"
    if (width, height) == OUTPUT_1080 or (width or 0) <= 1080:
        maxrate = f"{int(TRACK3_MAX_MBPS_1080)}M"
        bufsize = f"{int(TRACK3_MAX_MBPS_1080 * 2)}M"
    else:
        max_mbps = int(round(TRACK3_MAX_MBPS_1080 * scale))
        maxrate = f"{max_mbps}M"
        bufsize = f"{max_mbps * 2}M"
    return minrate, maxrate, bufsize


def fallback_video_bitrate(width: int, height: int) -> str:
    scale = max(1.0, pixel_scale(width, height))
    if (width, height) == OUTPUT_1080 or (width or 0) <= 1080:
        return FALLBACK_BITRATE_1080
    return f"{int(round(14 * scale))}M"


def final_codec_args(preview: bool, width: int = 1080, height: int = 1920, track: str | None = None) -> list[str]:
    """V3.5 single-pass perceptual encode: clean CRF 17 (optional VBV ceiling on Track 3, no minrate stuffing)."""
    if preview:
        return "-c:v libx264 -preset veryfast -crf 23 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart".split()
    args = f"-c:v libx264 -preset slow -crf {FINAL_CRF} -pix_fmt yuv420p".split()
    if track == "track3":
        _, mx, buf = vbv_for(width, height)
        args += ["-maxrate", mx, "-bufsize", buf]
    args += "-c:a aac -b:a 192k -movflags +faststart".split()
    return args


def scale_vf(w: int, h: int, sharpen: bool = True) -> str:
    base = f"scale={w}:{h}:flags=lanczos"
    return f"{base},{UNSHARP}" if sharpen else base


def _needs_fallback(info: dict, track: str | None, width: int) -> bool:
    size_mb = info.get("file_size_mb")
    if size_mb is not None and size_mb < MIN_FILE_MB:
        return True
    if track == "track3":
        br = info.get("video_bitrate_mbps")
        if br is None or br < TRACK3_MIN_MBPS:
            return True
    return False


def ensure_delivery(
    path: str,
    track: str | None = None,
    width: int | None = None,
    height: int | None = None,
    allow_reencode: bool = False,
) -> str:
    """V3.5: avoid lossy post-render re-encoding of an already CRF-17 MP4.

    Re-encoding an already compressed file only adds generation loss without
    restoring detail. Retained as a non-destructive check unless allow_reencode=True.
    """
    if not allow_reencode:
        return path
    info = probe_output(path)
    w = width or info.get("width") or OUTPUT_1080[0]
    h = height or info.get("height") or OUTPUT_1080[1]
    if not _needs_fallback(info, track, w):
        return path
    target = fallback_video_bitrate(w, h)
    mn, mx, buf = vbv_for(w, h)
    if track != "track3":
        mn, mx, buf = "10M", "22M", "44M"
        target = FALLBACK_BITRATE_1080
    fd, tmp = tempfile.mkstemp(suffix=".mp4", prefix="v35_fallback_")
    os.close(fd)
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-i", path,
        "-c:v", "libx264", "-preset", "slow",
        "-b:v", target, "-minrate", mn, "-maxrate", mx, "-bufsize", buf,
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        tmp,
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        os.replace(tmp, path)
    except subprocess.CalledProcessError as e:
        if os.path.isfile(tmp):
            os.remove(tmp)
        raise RuntimeError(f"V3.5 fallback encode failed: {e.stderr[-2000:] if e.stderr else e}") from e
    return path


def quality_fields(video: str, crop_recs: list[dict] | None = None) -> dict:
    info = probe_output(video)
    recs = crop_recs or []
    widths = [int(r["crop_width"]) for r in recs if r.get("crop_width")]
    zooms = [float(r["upscale"]) for r in recs if r.get("upscale") is not None]
    br = info.get("video_bitrate_mbps")
    size = info.get("file_size_mb")
    return {
        "video_bitrate_mbps": None if br is None else round(float(br), 3),
        "file_size_mb": None if size is None else round(float(size), 3),
        "min_crop_width_px": min(widths) if widths else None,
        "max_zoom_factor": None if not zooms else round(max(zooms), 4),
        "width": info.get("width"),
        "height": info.get("height"),
        "fps": info.get("fps"),
        "duration_sec": info.get("duration_sec"),
    }


def merge_quality_into_meta(meta_path: str, fields: dict) -> str:
    """Write/update the four V3.4 delivery fields on meta.json (keep other keys)."""
    data = {}
    if meta_path and os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as fh:
                data = json.load(fh) or {}
        except (OSError, json.JSONDecodeError):
            data = {}
    if not isinstance(data, dict):
        data = {}
    for k in QUALITY_FIELDS:
        if k in fields:
            data[k] = fields[k]
    parent = os.path.dirname(os.path.abspath(meta_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    return meta_path
