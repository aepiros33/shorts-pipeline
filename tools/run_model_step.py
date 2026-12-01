#!/usr/bin/env python3
"""Run a specific pipeline role with its pinned Antigravity CLI model.

Reads model assignments from sequences/SEQ_SLIM_IDOLCHU/model_routing.json:
  - sourcing_and_video -> gemini-4-neon-high
  - copywriter         -> claude-opus-5-5-high

Usage:
  python tools/run_model_step.py --role copywriter --prompt-file work/copy_prompt.md --out work/copy_result.txt
  python tools/run_model_step.py --role copywriter --prompt "스토리라인과 자막 초안을 작성해줘"
  python tools/run_model_step.py --list
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ROUTING_PATH = REPO_ROOT / "sequences" / "SEQ_SLIM_IDOLCHU" / "model_routing.json"


def load_routing() -> dict:
    if not ROUTING_PATH.is_file():
        sys.exit(f"ERROR: routing config not found: {ROUTING_PATH}")
    return json.loads(ROUTING_PATH.read_text(encoding="utf-8"))


def main() -> int:
    routing = load_routing()
    roles = routing.get("roles", {})

    ap = argparse.ArgumentParser(description="Run a SEQ_SLIM_IDOLCHU role on its pinned agy model.")
    ap.add_argument("--list", action="store_true", help="Print configured roles and models, then exit.")
    ap.add_argument("--role", choices=sorted(roles.keys()), help="Role to run (from model_routing.json).")
    ap.add_argument("--model", help="Optional explicit model ID override.")
    ap.add_argument("--prompt", help="Inline prompt text.")
    ap.add_argument("--prompt-file", help="Path to UTF-8 text/markdown prompt file.")
    ap.add_argument("--out", help="Optional output file path to write the model response (UTF-8).")
    ap.add_argument("--timeout", type=int, default=300, help="Timeout in seconds (default 300).")
    args = ap.parse_args()

    if args.list:
        for key, info in roles.items():
            print(f"{key}\t{info['model']}\t{info['display_name']}\t({info['label']})")
        return 0

    if not args.role and not args.model:
        ap.error("Specify --role (or --model), or use --list.")

    model = args.model or roles[args.role]["model"]

    if args.prompt_file:
        prompt_text = Path(args.prompt_file).read_text(encoding="utf-8")
    elif args.prompt:
        prompt_text = args.prompt
    elif not sys.stdin.isatty():
        prompt_text = sys.stdin.read()
    else:
        ap.error("Provide --prompt, --prompt-file, or pipe prompt via stdin.")

    agy_bin = shutil.which("agy") or shutil.which("agy.exe")
    if not agy_bin:
        sys.exit("ERROR: 'agy' CLI not found on PATH.")

    cmd = [
        agy_bin,
        "--model",
        model,
        "--disable-slash-commands",
        "-p",
        prompt_text,
    ]

    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")

    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=args.timeout,
        env=env,
    )

    if proc.returncode != 0:
        sys.stderr.write(f"ERROR: agy exited with code {proc.returncode}\n")
        if proc.stderr:
            sys.stderr.write(proc.stderr + "\n")
        return proc.returncode

    output = proc.stdout.strip()
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output + "\n", encoding="utf-8")
        print(f"OK [{model}] -> {out_path}")
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
