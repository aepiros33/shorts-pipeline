#!/usr/bin/env python3
"""Measure a rendered reel into the meta.json fields validate_reel_v3.py reads (0 tokens; ffprobe/ffmpeg only).
Generalised from reels/*/check_specs.py (same formulas), without the per-reel extras or contact sheet.
usage: python3 tools/measure_reel.py VIDEO.mp4 CUTLIST.json --reel-dir REEL_DIR --out meta_gate.json"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import wave

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from validate_reel_v3 import collect_subtitle_beats  # noqa: E402
from crop_quality import inspect_cuts, source_heights_map  # noqa: E402
from output_quality import quality_fields  # noqa: E402

YT_ID = re.compile(r"(?:youtu\.be/|[?&]v=|shorts/|embed/)([A-Za-z0-9_-]{11})")


def _src_id(s: str) -> str:
    m = YT_ID.search(s or "")
    return m.group(1) if m else os.path.basename(s or "").split(".")[0]


def measure(video: str, cl: dict, reel_dir: str) -> dict:
    pr = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate",
         "-show_entries", "format=duration", "-of", "json", video], capture_output=True, text=True, check=True).stdout)
    st = pr["streams"][0]
    n, d = map(int, st["r_frame_rate"].split("/"))
    dur = float(pr["format"]["duration"])
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", video, "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r)[-1])
    tp = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", r)[-1])
    with tempfile.TemporaryDirectory() as td:
        f0, a0p = os.path.join(td, "f0.png"), os.path.join(td, "a0.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video, "-frames:v", "1", "-vf", "format=gray", f0], check=True)
        with Image.open(f0) as _im:
            luma = float(np.asarray(_im).mean())
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-t", "1", "-i", video, "-ac", "1", "-ar", "16000", a0p], check=True)
        with wave.open(a0p) as w:
            a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float) / 32768
    hop = 160
    onset = next((i / 16000 for i in range(0, len(a) - hop, hop)
                  if 20 * np.log10(np.sqrt(np.mean(a[i:i + hop] ** 2)) + 1e-9) > -40), 9.9)
    cuts = cl["cuts"]
    durs = [round(c["out"][1] - c["out"][0], 3) for c in cuts]
    late = [c for c in cuts if c["out"][0] >= dur * 0.5] or cuts[-1:]
    max_late = max(c["out"][1] - c["out"][0] for c in late)
    th = sum(c["out"][1] - c["out"][0] for c in cuts if c.get("talking_head")) / dur
    beats = collect_subtitle_beats(cl)
    prev, gap = (beats[0]["t0"] if beats else 0.0), 0.0
    for b in beats:
        gap = max(gap, b["t0"] - prev)
        prev = max(prev, b["t1"])
    if beats:
        gap = max(gap, dur - 0.8 - prev)
    first_body = min((b["t0"] for b in beats), default=9.9)
    credits = [c["out"][0] + float(c.get("credit_at", 0)) for c in cuts if c.get("credit")]
    last3 = " ".join(b["text"] for b in beats if b["t1"] > dur - 3.0)
    srcs = {_src_id(c.get("url") or c.get("src_file") or c.get("local", "")) for c in cuts}
    srcs |= {_src_id(s.get("file", "")) for s in (cl.get("audio_plan") or {}).get("segs", [])}
    srcs.discard("")
    # V3.3 Track 3: cuts timeline + audio jump counts for the gate
    cut_objs, audio_segs = [], []
    for c in cuts:
        sr = c.get("src_range") or []
        if len(sr) >= 2:
            start, end = float(sr[0]), float(sr[1])
        else:
            start = float(c.get("src_ss") or 0)
            end = start + (float(c["out"][1]) - float(c["out"][0]))
        cut_objs.append({"source": c.get("src_file") or c.get("file"), "start": start, "end": end,
                         "out": c.get("out"), "n": c.get("n")})
    plan = (cl.get("audio_plan") or {}).get("segs") or []
    if plan:
        for s in plan:
            ss = float(s.get("ss") or 0); dur_s = float(s.get("dur") or 0)
            audio_segs.append({"source": s.get("file"), "start": ss, "end": ss + dur_s, "dur": dur_s,
                               "at": s.get("at")})
    else:
        for c, d0 in zip(cuts, durs):
            sr = c.get("src_range") or []
            start = float(sr[0]) if len(sr) >= 2 else float(c.get("src_ss") or 0)
            audio_segs.append({"source": c.get("src_file") or c.get("file"), "start": start,
                               "end": start + d0, "dur": d0, "at": c["out"][0]})
    short_jumps = disjoint = 0
    for i in range(1, len(audio_segs)):
        prev, cur = audio_segs[i - 1], audio_segs[i]
        same = prev.get("source") == cur.get("source")
        cont = same and abs(float(cur["start"]) - float(prev["end"])) <= 0.35
        if cont:
            continue
        disjoint += 1
        if float(prev["dur"]) <= 2.0 + 1e-6 or float(cur["dur"]) <= 2.0 + 1e-6:
            short_jumps += 1

    meta = dict(width=st["width"], height=st["height"], fps=n / d, duration_sec=dur, cut_durations=durs,
                cuts=cut_objs, audio_segments=audio_segs, audio_jump_count=short_jumps,
                audio_disjoint_count=disjoint,
                max_late_cut_sec=max_late, first_frame_luma=luma, first_audio_onset_sec=onset,
                first_body_sub_start_sec=first_body, first_credit_start_sec=min(credits) if credits else 9.9,
                lufs=lufs, true_peak_dbfs=tp, unique_sources=len(srcs), talking_head_ratio=th, max_sub_gap_sec=gap,
                last_3s_subtitle=last3, mp4=os.path.abspath(video), sub_beats=beats)
    if credits:
        meta["credit_start_sec"] = min(credits)
    # V3.4: source resolution + crop upscale (read src/*.mp4.json and ffprobe originals)
    roots = [os.path.dirname(os.path.abspath(video)), reel_dir]
    out_w, out_h = int(st["width"]), int(st["height"])
    crop_recs = inspect_cuts(cuts, roots, out_w=out_w, out_h=out_h)
    meta["crops"] = crop_recs
    meta["source_heights"] = source_heights_map(crop_recs)
    ups = [r["upscale"] for r in crop_recs if r.get("upscale") is not None]
    meta["max_upscale"] = max(ups) if ups else None
    q = quality_fields(video, crop_recs)
    meta["video_bitrate_mbps"] = q["video_bitrate_mbps"]
    meta["file_size_mb"] = q["file_size_mb"]
    meta["min_crop_width_px"] = q["min_crop_width_px"]
    meta["max_zoom_factor"] = q["max_zoom_factor"]

    if cl.get("watermark"):
        meta["channel"] = cl["watermark"]
    t = os.path.join(reel_dir, "yt_title.txt")
    if os.path.isfile(t):
        line = open(t, encoding="utf-8").read().strip()
        meta["yt_title_full"] = line
        meta["yt_title_body"] = line.split("#")[0].strip()
    c = os.path.join(reel_dir, "caption.txt")
    if os.path.isfile(c):
        lines = open(c, encoding="utf-8").read().splitlines()
        meta["caption_line1"] = lines[0] if lines else ""
        meta["caption_lines"] = lines
    return meta


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("cutlist")
    ap.add_argument("--reel-dir", help="default: cutlist folder")
    ap.add_argument("--out", required=True)
    A = ap.parse_args()
    reel_dir = A.reel_dir or os.path.dirname(os.path.abspath(A.cutlist))
    cl = json.load(open(A.cutlist, encoding="utf-8"))
    m = measure(A.video, cl, reel_dir)
    json.dump(m, open(A.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(A.out)
    # V3.3: also write reel_dir/meta.json so Track 3 cuts / audio_jump_count are at a stable path
    meta_json = os.path.join(reel_dir, "meta.json")
    slim = {k: m[k] for k in ("cuts", "cut_durations", "audio_segments", "audio_jump_count",
                              "audio_disjoint_count", "duration_sec",
                              "width", "height", "fps",
                              "source_heights", "crops", "max_upscale",
                              "video_bitrate_mbps", "file_size_mb",
                              "min_crop_width_px", "max_zoom_factor") if k in m}
    slim["track"] = cl.get("track")
    slim["slug"] = cl.get("slug")
    json.dump(slim, open(meta_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(meta_json)
