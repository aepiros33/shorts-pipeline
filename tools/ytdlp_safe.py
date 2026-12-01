#!/usr/bin/env python3
"""Shared yt-dlp wrapper for the 아이돌츄tv pipeline.

Every sourcing, subtitle, heatmap, or download call must go through this
helper (or tools/ytdlp_safe.sh). It always injects:

  --sleep-requests 2 --sleep-interval 3 --max-sleep-interval 7 --retries 2

Rules:
  * Minimize calls per search: use --flat-playlist for discovery. Fetch
    player info, heatmaps, or auto-subs only for the chosen candidate.
    Cached <id>.info.json is reused and must not be refetched.
  * If output contains "Sign in to confirm you're not a bot" (any apostrophe glyph), stop at once
    with no retry and no fallback. Append one line to logs/ytdlp_block.log
    in the form `[KST time | target URL | stage | error]` and exit 2.
  * Main-account cookies are banned. --cookies, --cookies-from-browser, and
    any cookies.txt (아이돌츄tv / Fatal K included) are refused even when a
    bot block has already appeared.
  * Downloads (not metadata/search/subtitles) use a fixed 4K-first format:
      -f "bv*[height>=2160][ext=mp4]+ba/bv*[height>=2160]+ba/bv*[height>=1080]+ba/best"
    plus --merge-output-format mp4. Caller -f / --format is replaced.
    Actual downloaded height is logged to logs/ytdlp_download.log (SABR may
    cap formats without cookies; cookies stay banned).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
BOT_MARK = "Sign in to confirm you're not a bot"
# YouTube / yt-dlp may emit typographic apostrophes (’, ‘, ‛, ʼ, …).
_BOT_QUOTE_TRANS = str.maketrans({
    "‘": "'",  # left single quotation mark ‘
    "’": "'",  # right single quotation mark ’
    "‚": "'",  # single low-9 quotation mark
    "‛": "'",  # single high-reversed-9 quotation mark ‛
    "′": "'",  # prime
    "ʼ": "'",  # modifier letter apostrophe
    "ʹ": "'",  # modifier letter prime
    "´": "'",  # acute accent
    "`": "'",  # grave accent / backtick
})


def normalize_quotes(text: str) -> str:
    """Fold curly / typographic apostrophes to ASCII so bot-check is reliable."""
    return (text or "").translate(_BOT_QUOTE_TRANS)
SAFE_SLEEP_ARGS = [
    "--sleep-requests",
    "2",
    "--sleep-interval",
    "3",
    "--max-sleep-interval",
    "7",
    "--retries",
    "2",
]
# V3.4: 4K-first format for actual downloads (not metadata / search / subs).
DEFAULT_FORMAT = (
    "bv*[height>=2160][ext=mp4]+ba/bv*[height>=2160]+ba/bv*[height>=1080]+ba/best"
)
_FORMAT_FLAGS = {"-f", "--format", "--merge-output-format", "--format-sort", "-S", "--format-sort-force"}
_DOWNLOAD_PRINT = "after_move:download_meta\t%(id)s\t%(width)s\t%(height)s\t%(filepath)s"
DOWNLOAD_LOG = "ytdlp_download.log"

# Flags we inject; strip user copies so they cannot weaken or duplicate them.
_MANAGED_FLAGS = {
    "--sleep-requests",
    "--sleep-interval",
    "--max-sleep-interval",
    "--retries",
}
_COOKIE_FLAGS = ("--cookies", "--cookies-from-browser")
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


class YtdlpBlocked(RuntimeError):
    """Raised when YouTube serves the bot-confirmation interstitial."""


class CookieBanError(ValueError):
    """Raised when a cookies flag or cookies.txt path is present."""


def repo_root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def default_block_log() -> str:
    return os.path.join(repo_root(), "logs", "ytdlp_block.log")


def default_download_log() -> str:
    return os.path.join(repo_root(), "logs", DOWNLOAD_LOG)


def default_cache_dir() -> str:
    return os.path.join(repo_root(), "logs", "ytdlp_cache")


def ytdlp_bin() -> list[str]:
    found = shutil.which("yt-dlp")
    if found:
        return [found]
    return [sys.executable, "-m", "yt_dlp"]


def extract_url(args: list[str] | None) -> str:
    """Best-effort target URL or ytsearch query from argv."""
    if not args:
        return ""
    for item in reversed(args):
        if not item or item.startswith("-"):
            continue
        if item.startswith("http://") or item.startswith("https://") or item.startswith("ytsearch"):
            return item
        if _VIDEO_ID_RE.match(item):
            return f"https://www.youtube.com/watch?v={item}"
    return ""


def video_id_from_target(target: str) -> str | None:
    if not target:
        return None
    if _VIDEO_ID_RE.match(target):
        return target
    raw = target.strip()
    if raw.startswith("ytsearch"):
        return None
    parsed = urlparse(raw)
    host = (parsed.netloc or "").lower()
    path = parsed.path or ""
    if "youtu.be" in host:
        slug = path.strip("/").split("/")[0]
        return slug if _VIDEO_ID_RE.match(slug) else None
    if "youtube.com" in host or "youtube-nocookie.com" in host:
        qs = parse_qs(parsed.query or "")
        if qs.get("v") and _VIDEO_ID_RE.match(qs["v"][0]):
            return qs["v"][0]
        for prefix in ("/shorts/", "/live/", "/embed/", "/v/"):
            if prefix in path:
                slug = path.split(prefix, 1)[1].split("/")[0]
                return slug if _VIDEO_ID_RE.match(slug) else None
        slug = path.strip("/").split("/")[-1]
        return slug if _VIDEO_ID_RE.match(slug) else None
    return None


def infer_stage(args: list[str]) -> str:
    joined = " ".join(args)
    if any(a.startswith("ytsearch") for a in args):
        return "search"
    if "--write-comments" in args:
        return "comments"
    if "--write-auto-sub" in args or "--write-auto-subs" in args or "--write-subs" in args or "--write-sub" in args:
        return "subtitles"
    if "heatmap" in joined:
        return "heatmap"
    if "--dump-json" in args or "--dump-single-json" in args or "--write-info-json" in args or "--skip-download" in args:
        return "metadata"
    return "download"


def refuse_cookies(args: list[str]) -> None:
    """Reject main-account cookies in any form."""
    for i, raw in enumerate(args):
        item = raw.strip()
        lower = item.lower()
        for flag in _COOKIE_FLAGS:
            if item == flag or item.startswith(flag + "="):
                raise CookieBanError(
                    "본계정 쿠키 금지: --cookies / --cookies-from-browser 는 "
                    "아이돌츄tv·Fatal K 포함 어떤 경우에도 쓰지 마세요."
                )
        base = os.path.basename(item.split("=", 1)[-1]).lower()
        if base == "cookies.txt" or base.endswith(".cookies.txt"):
            raise CookieBanError(
                "본계정 쿠키 금지: cookies.txt 는 아이돌츄tv·Fatal K 포함 "
                "절대 연결하지 마세요."
            )
        # Flag value on the next argv token.
        if item in _COOKIE_FLAGS and i + 1 < len(args):
            raise CookieBanError(
                "본계정 쿠키 금지: --cookies / --cookies-from-browser 는 "
                "아이돌츄tv·Fatal K 포함 어떤 경우에도 쓰지 마세요."
            )


def _strip_flags(args: list[str], flags: set[str]) -> list[str]:
    """Drop user-supplied copies of the given flags (and their values)."""
    out: list[str] = []
    skip_value = False
    for item in args:
        if skip_value:
            skip_value = False
            continue
        key = item.split("=", 1)[0]
        if key in flags:
            if "=" not in item:
                skip_value = True
            continue
        out.append(item)
    return out


def _strip_managed_flags(args: list[str]) -> list[str]:
    return _strip_flags(args, _MANAGED_FLAGS)


def build_cmd(user_args: list[str]) -> list[str]:
    refuse_cookies(user_args)
    cleaned = _strip_managed_flags(list(user_args))
    cmd = ytdlp_bin() + SAFE_SLEEP_ARGS
    if infer_stage(cleaned) == "download":
        cleaned = _strip_flags(cleaned, _FORMAT_FLAGS)
        cmd += [
            "-f",
            DEFAULT_FORMAT,
            "--merge-output-format",
            "mp4",
            "--print",
            _DOWNLOAD_PRINT,
        ]
    return cmd + cleaned


def log_block(url: str, stage: str, error: str, log_path: str | None = None) -> str:
    path = log_path or default_block_log()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    stamp = datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S KST")
    # Keep the line to a single (truncated) error; never log credentials.
    err = " ".join((error or BOT_MARK).split())
    if len(err) > 300:
        err = err[:297] + "..."
    line = f"[{stamp} | {url or '(unknown)'} | {stage or 'unspecified'} | {err}]\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
    return line.strip()


def _contains_bot_mark(text: str) -> bool:
    return bool(text) and BOT_MARK in normalize_quotes(text)


def _run_watched(cmd: list[str], stage: str, url: str, log_path: str | None) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    chunks: dict[str, list[str]] = {"out": [], "err": []}
    blocked: dict[str, str | bool] = {"hit": False, "text": ""}

    def reader(stream, key: str) -> None:
        try:
            assert stream is not None
            while True:
                line = stream.readline()
                if line == "":
                    break
                chunks[key].append(line)
                if _contains_bot_mark(line) or _contains_bot_mark("".join(chunks[key][-30:])):
                    blocked["hit"] = True
                    blocked["text"] = line.strip() or BOT_MARK
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    return
        finally:
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    threads = [
        threading.Thread(target=reader, args=(proc.stdout, "out")),
        threading.Thread(target=reader, args=(proc.stderr, "err")),
    ]
    for thread in threads:
        thread.daemon = True
        thread.start()
    proc.wait()
    for thread in threads:
        thread.join(timeout=5)
    out = "".join(chunks["out"])
    err = "".join(chunks["err"])
    combined = out + "\n" + err
    if blocked["hit"] or _contains_bot_mark(combined):
        snippet = str(blocked["text"] or BOT_MARK)
        logged = log_block(url, stage, snippet, log_path=log_path)
        raise YtdlpBlocked(
            f"봇 차단 감지, 재시도하지 않습니다. {logged}"
        )
    return subprocess.CompletedProcess(cmd, proc.returncode or 0, out, err)



_DOWNLOAD_META_RE = re.compile(
    r"^download_meta\t([^\t]*)\t([^\t]*)\t([^\t]*)\t(.*)$", re.M
)


def _parse_int(value) -> int | None:
    try:
        if value in (None, "", "NA", "None", "none"):
            return None
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _probe_height(path: str) -> int | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        raw = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", path,
            ],
            capture_output=True, text=True, check=True,
        ).stdout
        st = json.loads(raw)["streams"][0]
        return int(st.get("height") or 0) or None
    except (subprocess.CalledProcessError, KeyError, ValueError, json.JSONDecodeError, OSError, IndexError):
        return None


def log_download_height(
    user_args: list[str],
    result: subprocess.CompletedProcess,
    *,
    url: str | None = None,
    log_path: str | None = None,
) -> dict | None:
    """Parse yt-dlp output, log actual downloaded height, never credentials."""
    text = f"{result.stdout or ''}\n{result.stderr or ''}"
    vid = width = height = path = None
    m = _DOWNLOAD_META_RE.search(text)
    if m:
        vid, width, height, path = m.group(1), m.group(2), m.group(3), m.group(4).strip()
    width_i = _parse_int(width)
    height_i = _parse_int(height)
    if height_i is None and path:
        height_i = _probe_height(path)
    if height_i is None:
        # Last-resort: Destination / Merging lines + probe
        dests = re.findall(r'(?:Destination:|Merging formats into )["\']?([^\n"\']+)', text)
        for dest in reversed(dests):
            dest = dest.strip().strip('"')
            h = _probe_height(dest)
            if h:
                path = dest
                height_i = h
                break
    target = url or extract_url(user_args) or ""
    note = ""
    if height_i is not None and height_i < 2160:
        note = (
            "below 2160 (SABR/format cap possible without cookies; cookies still banned)"
        )
    line_bits = [
        datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S KST"),
        target or "(unknown)",
        f"height={height_i if height_i is not None else 'unknown'}",
    ]
    if width_i:
        line_bits.append(f"width={width_i}")
    if vid:
        line_bits.append(f"id={vid}")
    if path:
        line_bits.append(f"file={path}")
    if note:
        line_bits.append(note)
    line = " | ".join(line_bits)
    out_log = log_path or default_download_log()
    os.makedirs(os.path.dirname(os.path.abspath(out_log)), exist_ok=True)
    with open(out_log, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    # Sidecar next to the file so measure/meta can see the height later.
    if path and os.path.isfile(path):
        side = path + ".download_meta.json"
        try:
            with open(side, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "id": vid,
                        "url": target,
                        "width": width_i,
                        "height": height_i,
                        "file": path,
                        "note": note or None,
                    },
                    handle,
                    ensure_ascii=False,
                    indent=1,
                )
        except OSError:
            pass
    msg = f"downloaded_height={height_i if height_i is not None else 'unknown'}"
    if note:
        msg += f" WARNING: {note}"
    print(msg, file=sys.stderr)
    return {"height": height_i, "width": width_i, "id": vid, "file": path, "log": out_log}


def cache_path_for(url: str, cache_dir: str | None = None) -> str | None:
    vid = video_id_from_target(url)
    if not vid:
        return None
    directory = cache_dir or default_cache_dir()
    return os.path.join(directory, f"{vid}.info.json")


def load_cached_info(url: str, cache_dir: str | None = None) -> dict | None:
    path = cache_path_for(url, cache_dir)
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        return None
    return None


def save_cached_info(url: str, data: dict, cache_dir: str | None = None) -> str | None:
    path = cache_path_for(url, cache_dir)
    if not path or not isinstance(data, dict):
        return None
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def _is_metadata_only(args: list[str]) -> bool:
    if "--dump-json" in args or "--dump-single-json" in args:
        return True
    return "--skip-download" in args and "--write-info-json" in args


def run_ytdlp(
    user_args: list[str],
    *,
    stage: str | None = None,
    url: str | None = None,
    cache_dir: str | None = None,
    use_cache: bool = True,
    log_path: str | None = None,
) -> subprocess.CompletedProcess:
    """Run yt-dlp with mandatory safe flags. Never retries a bot block."""
    refuse_cookies(user_args)
    target = url or extract_url(user_args)
    resolved_stage = stage or infer_stage(user_args)
    if use_cache and _is_metadata_only(user_args) and target:
        cached = load_cached_info(target, cache_dir)
        if cached is not None:
            payload = json.dumps(cached, ensure_ascii=False)
            return subprocess.CompletedProcess(
                ["(cache)", target], 0, payload + "\n", ""
            )
    cmd = build_cmd(user_args)
    result = _run_watched(cmd, resolved_stage, target, log_path)
    if (
        use_cache
        and result.returncode == 0
        and target
        and video_id_from_target(target)
        and ("--dump-json" in user_args or "--dump-single-json" in user_args)
        and result.stdout
    ):
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            save_cached_info(target, data, cache_dir)
    if result.returncode == 0 and resolved_stage == "download":
        try:
            log_download_height(user_args, result, url=target)
        except Exception as exc:  # noqa: BLE001 — never fail a good download on log
            print(f"download height log failed: {exc}", file=sys.stderr)
    return result


def dump_json(
    url: str,
    *,
    stage: str = "metadata",
    cache_dir: str | None = None,
    force: bool = False,
    extra_args: list[str] | None = None,
    log_path: str | None = None,
) -> dict:
    """Fetch one video's metadata. Reuses cached .info.json unless force=True.

    Call this only for the chosen candidate, never in a search loop.
    """
    if not url:
        raise ValueError("dump_json 에 URL 이 필요합니다.")
    refuse_cookies(extra_args or [])
    if not force:
        cached = load_cached_info(url, cache_dir)
        if cached is not None:
            return cached
    args = ["--skip-download", "--no-warnings", "--dump-json", url]
    if extra_args:
        args = extra_args + args
    result = run_ytdlp(
        args,
        stage=stage,
        url=url,
        cache_dir=cache_dir,
        use_cache=not force,
        log_path=log_path,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip() or f"yt-dlp exit {result.returncode}"
        raise RuntimeError(err)
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise RuntimeError("dump-json 결과가 객체가 아닙니다.")
    save_cached_info(url, data, cache_dir)
    return data


def split_wrapper_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    """Split optional wrapper flags from raw yt-dlp argv.

    Wrapper flags may appear before a `--`, or as --ytdlp-stage / --ytdlp-cache-dir
    anywhere before `--`. Everything after `--` (or the whole argv if no wrapper
    flags) is passed to yt-dlp.
    """
    parser = argparse.ArgumentParser(
        prog="ytdlp_safe.py",
        description="Safe yt-dlp wrapper. Pass yt-dlp arguments after -- or directly.",
    )
    parser.add_argument("--stage", "--ytdlp-stage", dest="stage", default=None)
    parser.add_argument("--cache-dir", "--ytdlp-cache-dir", dest="cache_dir", default=None)
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--block-log", default=None, help="override logs/ytdlp_block.log")
    if "--" in argv:
        idx = argv.index("--")
        wrap, rest = argv[:idx], argv[idx + 1 :]
        args = parser.parse_args(wrap)
        return args, rest
    # If the first args look like wrapper flags, parse known ones only.
    known = {"--stage", "--ytdlp-stage", "--cache-dir", "--ytdlp-cache-dir", "--no-cache", "--block-log"}
    if argv and (argv[0] in known or argv[0].split("=")[0] in known):
        args, rest = parser.parse_known_args(argv)
        return args, rest
    args = parser.parse_args([])
    return args, argv


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        wrap, user_args = split_wrapper_args(argv)
    except SystemExit as exc:
        return int(exc.code or 1)
    if not user_args:
        print(
            "usage: python3 tools/ytdlp_safe.py [--stage NAME] [--] <yt-dlp args>\n"
            "본계정 쿠키(--cookies, cookies.txt)는 금지입니다.",
            file=sys.stderr,
        )
        return 2
    try:
        result = run_ytdlp(
            user_args,
            stage=wrap.stage,
            cache_dir=wrap.cache_dir,
            use_cache=not wrap.no_cache,
            log_path=wrap.block_log,
        )
    except CookieBanError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except YtdlpBlocked as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if result.stdout:
        sys.stdout.write(result.stdout)
        if not result.stdout.endswith("\n"):
            sys.stdout.write("\n")
    if result.stderr:
        sys.stderr.write(result.stderr)
        if not result.stderr.endswith("\n"):
            sys.stderr.write("\n")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
