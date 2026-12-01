#!/usr/bin/env python3
"""Write a Drive-bound reel meta file that includes the pinned-comment text.

Automatic commentThreads.insert after upload is retired. The comment text
lives in drive_meta.json (and comment.txt) and is uploaded to Google Drive
alongside the reel so it can be posted by hand in Studio if needed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
META_NAME = "drive_meta.json"


def _read_optional(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8") as handle:
        return handle.read().replace("\r\n", "\n").replace("\r", "\n").strip()


def first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def build_drive_meta(reel_dir: str, extra: dict | None = None) -> dict:
    reel_dir = os.path.abspath(reel_dir)
    slug = os.path.basename(reel_dir.rstrip("/"))
    title = first_line(_read_optional(os.path.join(reel_dir, "yt_title.txt")))
    comment = _read_optional(os.path.join(reel_dir, "comment.txt"))
    caption = _read_optional(os.path.join(reel_dir, "caption.txt"))
    meta = {
        "slug": slug,
        "title": title,
        "pinned_comment": comment,
        "caption": caption,
        "created_at_kst": datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S KST"),
        "auto_comment_api": "disabled",
        "note": (
            "공개 후 자동 댓글 API(commentThreads.insert)는 폐기되었습니다. "
            "고정댓글 문구는 이 파일과 comment.txt 에만 있습니다. "
            "필요하면 유튜브 스튜디오에서 직접 달아 주세요."
        ),
    }
    if extra:
        meta.update(extra)
    return meta


def write_drive_meta(reel_dir: str, dests: list[str] | None = None, extra: dict | None = None) -> list[str]:
    """Write drive_meta.json into the reel dir and any extra destinations."""
    reel_dir = os.path.abspath(reel_dir)
    os.makedirs(reel_dir, exist_ok=True)
    meta = build_drive_meta(reel_dir, extra=extra)
    targets = [os.path.join(reel_dir, META_NAME)]
    if dests:
        for dest in dests:
            path = os.path.abspath(dest)
            if os.path.isdir(path) or path.endswith(os.sep):
                os.makedirs(path, exist_ok=True)
                targets.append(os.path.join(path, META_NAME))
            else:
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                targets.append(path)
    written = []
    payload = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
    for path in targets:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(payload)
        written.append(path)
    return written


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="릴 폴더의 comment.txt 를 drive_meta.json 으로 묶어 Drive 업로드용으로 남깁니다."
    )
    parser.add_argument("reel_dir", help="reels/<slug> 경로")
    parser.add_argument(
        "--also",
        action="append",
        default=[],
        help="추가로 같은 파일을 쓸 경로(QC 패키지 폴더 등). 여러 번 가능.",
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not os.path.isdir(args.reel_dir):
        print(f"릴 폴더가 없습니다: {args.reel_dir}", file=sys.stderr)
        return 1
    written = write_drive_meta(args.reel_dir, dests=args.also or None)
    print("drive_meta.json 작성:")
    for path in written:
        print(path)
    meta = build_drive_meta(args.reel_dir)
    comment = meta.get("pinned_comment") or "(comment.txt 없음)"
    print("--- 고정댓글 문구 ---")
    print(comment)
    return 0


if __name__ == "__main__":
    sys.exit(main())
