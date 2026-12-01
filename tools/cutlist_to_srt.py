#!/usr/bin/env python3
"""Export the on-screen subtitle beats of a cutlist.json to .srt (for validate_reel_v3.py --sub).
Same beats as the renderer/validator (tools/validate_reel_v3.collect_subtitle_beats); [highlight] brackets stripped.
usage: python3 tools/cutlist_to_srt.py CUTLIST.json OUT.srt"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from validate_reel_v3 import collect_subtitle_beats  # noqa: E402


def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def cutlist_to_srt(cl: dict) -> str:
    out = []
    for i, b in enumerate(collect_subtitle_beats(cl), 1):
        text = re.sub(r"[\[\]]", "", b["text"])
        out.append(f"{i}\n{_ts(b['t0'])} --> {_ts(b['t1'])}\n{text}\n")
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    cl = json.load(open(sys.argv[1], encoding="utf-8"))
    open(sys.argv[2], "w", encoding="utf-8").write(cutlist_to_srt(cl))
    print(sys.argv[2])
