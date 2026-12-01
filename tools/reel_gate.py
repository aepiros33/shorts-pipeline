#!/usr/bin/env python3
"""0-token pipeline gates (pure scripts, no LLM). Order: 유진 -> [sourcing gate] -> 카리나 render -> [reel gate] -> 원영 QC.

  python3 tools/reel_gate.py sourcing --candidate reels/<slug>/candidate.json --channel idolchu --slot "2026-11-25 17:00"
      runs tools/validate_sourcing.py against posted_log.md, writes reels/<slug>/sourcing_gate.json.
      PASS -> 카리나 제작 진행.  FAIL -> 제작 금지, 유진이 사유 보고 후 재선정.
  python3 tools/reel_gate.py reel --video MEDIA/<name>_9x16_yt_<date>_v<N>.mp4 --cutlist reels/<slug>/cutlist.json [--channel idolchu]
      measures the mp4 (tools/measure_reel.py), exports subtitles (tools/cutlist_to_srt.py), then runs
      tools/validate_reel_v3.py --track --meta --sub --channel; writes reels/<slug>/reel_gate_v<N>.json.
      PASS -> 원영 QC로 넘김.  FAIL -> 원영 호출 금지, 카리나가 자체 수정 후 재렌더.
Both accept --dry-run (print verdict, always exit 0). Exit code: 0 PASS, 1 FAIL."""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

TOOLS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TOOLS)
PY = sys.executable or "python3"
sys.path.insert(0, TOOLS)
from validate_reel_v3 import normalize_channel  # noqa: E402

SOURCING_GATE_FILE = "sourcing_gate.json"


def _run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.stderr.strip():
        sys.stderr.write(p.stderr)
    try:
        res = json.loads(p.stdout)
    except json.JSONDecodeError:
        sys.stdout.write(p.stdout)
        raise SystemExit(f"gate script crashed: {' '.join(cmd)} (exit {p.returncode})")
    return res


def cmd_sourcing(a):
    reel_dir = a.reel_dir or os.path.dirname(os.path.abspath(a.candidate))
    cmd = [PY, os.path.join(TOOLS, "validate_sourcing.py"), "--candidate", a.candidate,
           "--posted-log", a.posted_log or os.path.join(REPO, "posted_log.md")]
    for flag, val in (("--channel", a.channel), ("--slot", a.slot), ("--as-of", a.as_of)):
        if val:
            cmd += [flag, val]
    if a.allow_boy_group:
        cmd.append("--allow-boy-group")
    res = _run(cmd)
    if not a.dry_run:
        json.dump(res, open(os.path.join(reel_dir, SOURCING_GATE_FILE), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if res["pass"]:
        print(f"SOURCING GATE PASS -> 카리나 제작 진행 (권장 길이 {res['recommended_duration']['min_sec']}~{res['recommended_duration']['max_sec']}초)")
    else:
        print("SOURCING GATE FAIL -> 제작 금지. 유진: 아래 사유 보고 후 재선정")
        for e in res["errors"]:
            print(f"  - {e}")
    return 0 if (res["pass"] or a.dry_run) else 1


def cmd_reel(a):
    cl = json.load(open(a.cutlist, encoding="utf-8"))
    reel_dir = a.reel_dir or os.path.dirname(os.path.abspath(a.cutlist))
    from validate_sourcing import check_cutlist_against_reference, load_sidecar_candidate
    ref_chk = check_cutlist_against_reference(cl, load_sidecar_candidate(reel_dir))
    if ref_chk["errors"]:
        res = {
            "pass": False,
            "errors": ref_chk["errors"],
            "warnings": ref_chk.get("warnings") or [],
            "reason": "reference_short_url used as an edit source or reference wording copied",
        }
        print(json.dumps(res, ensure_ascii=False, indent=1))
        print("REEL GATE FAIL -> 원영 호출 금지. 카리나 자체 수정 후 재렌더:")
        for e in res["errors"]:
            print(f"  - {e}")
        return 0 if a.dry_run else 1
    track = a.track or cl.get("track")
    if track not in ("track1", "track2", "track3"):
        raise SystemExit("reel gate: track missing — set cutlist 'track' or pass --track")
    channel = normalize_channel(a.channel or cl.get("channel") or cl.get("watermark") or "idolchu")
    m = re.search(r"_v(\d+)", os.path.basename(a.video))
    ver = m.group(1) if m else str(cl.get("version", "x")).lstrip("v")
    out_dir = reel_dir if not a.dry_run else tempfile.gettempdir()
    meta_p = os.path.join(out_dir, f"gate_meta_v{ver}.json")
    srt_p = os.path.join(out_dir, f"subs_v{ver}.srt")
    res_p = os.path.join(out_dir, f"reel_gate_v{ver}.json")
    subprocess.run([PY, os.path.join(TOOLS, "measure_reel.py"), a.video, a.cutlist, "--reel-dir", reel_dir, "--out", meta_p],
                   check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    subprocess.run([PY, os.path.join(TOOLS, "cutlist_to_srt.py"), a.cutlist, srt_p], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    cmd = [PY, os.path.join(TOOLS, "validate_reel_v3.py"), "--track", track, "--meta", meta_p, "--sub", srt_p,
           "--channel", channel, "--cutlist", a.cutlist, "--reel-dir", reel_dir, "--json-out", res_p]
    res = _run(cmd)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print(f"files: {meta_p} {srt_p} {res_p}")
    if res["pass"]:
        print("REEL GATE PASS -> 원영 QC로 넘김")
    else:
        print("REEL GATE FAIL -> 원영 호출 금지. 카리나 자체 수정 후 재렌더:")
        for e in res["errors"]:
            print(f"  - {e}")
    return 0 if (res["pass"] or a.dry_run) else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("sourcing")
    s.add_argument("--candidate", required=True)
    s.add_argument("--channel")
    s.add_argument("--slot")
    s.add_argument("--as-of")
    s.add_argument("--posted-log")
    s.add_argument("--reel-dir")
    s.add_argument("--allow-boy-group", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    r = sp.add_parser("reel")
    r.add_argument("--video", required=True)
    r.add_argument("--cutlist", required=True)
    r.add_argument("--track")
    r.add_argument("--channel")
    r.add_argument("--reel-dir")
    r.add_argument("--dry-run", action="store_true", help="write gate files to /tmp, always exit 0")
    a = ap.parse_args()
    return cmd_sourcing(a) if a.cmd == "sourcing" else cmd_reel(a)


if __name__ == "__main__":
    sys.exit(main())
