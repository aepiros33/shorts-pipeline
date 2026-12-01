#!/usr/bin/env python3
"""
validate_sourcing.py (Yujin Sourcing Zero-Token Gate)

소재 발굴 봇(유진)의 출력 후보(candidate.json)를 카리나(제작 봇)로 넘기기 전
로컬에서 0토큰으로 자동 필터링한다.

검증 항목:
1. posted_log.md 파싱 -> 48시간 내 동일 인물(채널별) 중복 차단
2. posted_log.md 파싱 -> 동일 클립 URL / YouTube Video ID 영구 중복 차단
3. 무대/직캠(track3) 2편 연속 선정 금지 (채널 밸런스 강제)
4. 신선도 검증 -> 원본일 14일 초과 시 화제 지표(최근 14일 내 10만+ URL) 필수
5. 타겟·금지 키워드 필터 -> 남돌, 순위/TOP5, 루머/학폭/열애, 비아이돌 일반 예능 차단
6. 재사용 콘텐츠 방어 -> 독립 소스(sources) 최소 2개 이상 필수
7. V3.2 참고/원본 분리 -> candidate.json의 reference_short_url(급상승 쇼츠, 구조 참고 전용)이 없거나,
   sources에 섞여 있으면(shorts/ / watch?v= / youtu.be / 쿼리 정규화) 즉시 FAIL.
   구조 브리프(structure_brief: flash_forward / second_hook / payoff_hard_cut)도 candidate.json에서 필수.
   cutlist.json으로 돌리는 레거시 경로에는 reference/브리프를 강제하지 않되, 값이 있으면 혼입 검사는 한다.
8. 트랙/채널별 권장 길이 자동 태깅 (아이돌 예능·서사 22~28초, 무대(track3) 18~22초, Fatal K 18~22초 — 2026-11-24 17:30 사용자 변경, 원본 Gemini값 12~16초; 아이돌츄tv 전 트랙 18~22초 — 오너 2026-11-24 17:45).
   YUJIN_SOURCING V3.2 브리프의 트랙별 권장(16~28초)은 참고용. 강제 길이는 기존 18~22초를 유지한다.

Usage:
  python3 validate_sourcing.py --candidate candidate.json --posted-log posted_log.md --channel idolchu

idolchu-reels integration (2026-11-24, source: Drive gemini/validate_sourcing.py 1b5ptj3GIU35dnFeFVAugD0sf6CYcjuYi):
  * Our posted_log.md is a bullet log, not a table:
      - 2026-11-23 22:11 KST | <title #Shorts #아이돌 #아티스트> | YT(아이돌츄tv) https://youtube.com/shorts/<id> | scheduled publishAt=...Z | note
    Mapped to: date = publishAt (UTC -> KST) if present else the logged time, logged_at = logged time,
    channel = YT(아이돌츄tv)/plain YT -> idolchu, YT(KpopIdol_tv) -> kpopidol, IG-only -> ig,
    artist = title cell (hashtags included, lowercased), track + source clip IDs = looked up from
    reels/<slug>/ (yt_video_id*.txt or yt_title.txt match -> cutlist*.json track / cut URLs / evidence URLs).
    Without the source-ID lookup the permanent clip-duplicate check would only see our own Shorts IDs.
  * --candidate also accepts a cutlist.json (track, yt_title.txt last hashtag -> artist, cut + evidence URLs -> sources,
    earliest evidence date -> original_date, watermark -> channel).
  * Channel aliases (@idolchu_tv, 아이돌츄tv, KpopIdol_tv, @kkkpopidol, @hot.hott.1, @fatalk_tv) accepted.
  * --as-of "YYYY-MM-DD HH:MM" replays the gate at a past time (ignores log lines logged after it).
  * 48h same-artist check is |other publish - candidate slot| < 48h (slot = planned_publish_at / --slot, else now),
    because posted_log.md also lists future scheduled uploads; stage-bias looks at the last post before the slot.
  * '비하' no longer matches inside '비하인드' (behind is a recommended category).
  * --dry-run prints the verdict but always exits 0.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional

KST_OFFSET = timedelta(hours=9)
REPO_ROOT = Path(__file__).resolve().parent.parent

CHANNEL_ALIASES: Dict[str, str] = {
    "idolchu": "idolchu", "@idolchu_tv": "idolchu", "idolchu_tv": "idolchu", "아이돌츄tv": "idolchu", "아이돌츄": "idolchu",
    "kpopidol": "kpopidol", "@kkkpopidol": "kpopidol", "kkkpopidol": "kpopidol", "kpopidol_tv": "kpopidol",
    "ig": "ig", "@hot.hott.1": "ig", "hot.hott.1": "ig", "instagram": "ig",
    "fatalk": "fatalk", "@fatalk_tv": "fatalk", "fatalk_tv": "fatalk", "fatal k": "fatalk", "fatal_k": "fatalk",
}


def normalize_channel(ch: Optional[str]) -> Optional[str]:
    if not ch:
        return None
    key = str(ch).strip().lower()
    return CHANNEL_ALIASES.get(key, key)


# 윤리/정책 위반 하드 금지어 (V3.5: '순위', '랭킹', '재결합' 제외 — 역주행/재결합 감동 서사 허용)
BANNED_KEYWORDS = [
    "학폭", "학교폭력", "열애", "열애설", "인성논란", "인성 논란",
    "루머", "성형", "외모비하", "비하", "갑질", "마약",
]

# 저효율 포맷 경고 키워드 (V3.5: ERROR -> WARN)
ADVISORY_LOW_RETENTION_KEYWORDS = [
    "top5", "top 5", "top10",
]

# 비아이돌 일반 예능 키워드 (아이돌 출연 명시 없을 때 경고/차단용)
GENERAL_VARIETY_ONLY_HINTS = [
    "개그콘서트", "코미디빅리그", "SNL", "일반인", "먹방 유튜버",
]

# 대표 보이그룹/남돌 필터 (필요 시 외부 JSON으로 확장 가능)
DEFAULT_BOY_GROUPS = {
    "방탄소년단", "bts", "세븐틴", "seventeen", "스트레이키즈", "stray kids", "스키즈",
    "엔시티", "nct", "엑소", "exo", "라이즈", "riize", "투어스", "tws", "보이넥스트도어",
    "제로베이스원", "zb1", "투모로우바이투게더", "txt", "엔하이픈", "enhypen",
    "에이티즈", "ateez", "더보이즈", "몬스타엑스", "트레저", "아스트로", "샤이니",
    "데이식스", "day6", "플레이브", "plave", "위너", "아이콘", "비투비",
}

# YouTube ID from shorts/, watch?v= (any query order), youtu.be, embed, live, /v/, bare 11-char IDs.
# Query extras (?si=, &t=, feature=share) are ignored after the 11-char id is taken.
_YT_ID = r"([A-Za-z0-9_-]{11})"
YT_ID_RE = re.compile(
    r"(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:[^#]*?&)?v=|shorts/|embed/|live/|v/)|youtu\.be/)" + _YT_ID,
    re.I,
)
_YT_V_PARAM = re.compile(r"[?&]v=" + _YT_ID)
_BARE_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?)")

STRUCTURE_BRIEF_REQUIRED = ("flash_forward", "second_hook", "payoff_hard_cut")
_PHRASE_NOISE = re.compile(r"[^0-9A-Za-z가-힣]+")


def extract_video_id(url: str) -> str:
    """Normalize a YouTube URL or raw id to the 11-char video id; otherwise return a lowered token."""
    s = (url or "").strip()
    if not s:
        return ""
    m = YT_ID_RE.search(s)
    if m:
        return m.group(1)
    m = _YT_V_PARAM.search(s)
    if m:
        return m.group(1)
    if _BARE_YT_ID.fullmatch(s):
        return s
    return s.lower()


def iter_source_urls(sources: Any) -> List[str]:
    if not sources:
        return []
    if isinstance(sources, str):
        return [sources.strip()] if sources.strip() else []
    urls: List[str] = []
    for item in sources:
        if isinstance(item, str):
            if item.strip():
                urls.append(item.strip())
        elif isinstance(item, dict):
            u = item.get("url") or item.get("uri") or item.get("src") or ""
            if u and str(u).strip():
                urls.append(str(u).strip())
    return urls


def _raw_reference_url(candidate: Dict[str, Any]) -> str:
    ref = candidate.get("reference_short_url") or candidate.get("reference_url") or ""
    if isinstance(ref, dict):
        ref = ref.get("url") or ""
    return str(ref).strip() if ref else ""


def reference_video_id(candidate: Dict[str, Any]) -> str:
    raw = _raw_reference_url(candidate)
    return extract_video_id(raw) if raw else ""


def _norm_phrase(s: str) -> str:
    return _PHRASE_NOISE.sub("", (s or "").lower())


def _flatten_texts(value: Any) -> List[str]:
    out: List[str] = []
    if value is None:
        return out
    if isinstance(value, str):
        t = value.strip()
        if t:
            out.append(t)
        return out
    if isinstance(value, (list, tuple)):
        for v in value:
            out.extend(_flatten_texts(v))
        return out
    if isinstance(value, dict):
        known = False
        for k in ("text", "banner", "subs", "subtitles", "lines", "headline", "copy"):
            if k in value:
                known = True
                out.extend(_flatten_texts(value[k]))
        if not known:
            for v in value.values():
                if isinstance(v, (str, list, tuple, dict)):
                    out.extend(_flatten_texts(v))
        return out
    return out


def collect_reference_texts(candidate: Dict[str, Any]) -> List[str]:
    texts: List[str] = []
    for key in ("reference_text", "reference_banner", "reference_subs", "reference_subtitles"):
        texts.extend(_flatten_texts(candidate.get(key)))
    brief = candidate.get("structure_brief") or {}
    if isinstance(brief, dict):
        texts.extend(_flatten_texts(brief.get("reference_text")))
    return [t for t in texts if len(_norm_phrase(t)) >= 4]


def collect_produced_texts(cutlist: Optional[Dict[str, Any]] = None, extra: Optional[Dict[str, Any]] = None) -> List[str]:
    texts: List[str] = []
    for src in (cutlist, extra):
        if not src:
            continue
        texts.extend(_flatten_texts(src.get("headline")))
        texts.extend(_flatten_texts(src.get("banner")))
        for c in src.get("cuts") or []:
            if not isinstance(c, dict):
                continue
            texts.extend(_flatten_texts(c.get("sub")))
            texts.extend(_flatten_texts(c.get("sub2")))
            texts.extend(_flatten_texts(c.get("subs")))
            texts.extend(_flatten_texts(c.get("headline")))
    return texts


def check_reference_text_overlap(
    produced: List[str],
    reference_texts: List[str],
    threshold: float = 0.85,
) -> List[str]:
    """0-token copy check. Only runs when reference_text (or sibling) fields exist. Don't require those fields."""
    errors: List[str] = []
    refs = [(t, _norm_phrase(t)) for t in reference_texts if len(_norm_phrase(t)) >= 4]
    if not refs:
        return errors
    flagged = set()
    for prod in produced:
        np = _norm_phrase(prod)
        if len(np) < 4:
            continue
        for raw, nr in refs:
            if nr in flagged:
                continue
            contained = (nr in np or np in nr) and min(len(nr), len(np)) >= 6
            ratio = SequenceMatcher(None, np, nr).ratio()
            if contained or ratio >= threshold:
                errors.append(
                    "Banner/subtitle text appears copied from the reference Short "
                    f"(overlap {ratio:.2f}): '{prod}' ~= '{raw}'"
                )
                flagged.add(nr)
                break
    return errors


def cutlist_source_urls(cutlist: Dict[str, Any]) -> List[str]:
    urls: List[str] = []
    for c in cutlist.get("cuts") or []:
        if not isinstance(c, dict):
            continue
        for k in ("url", "src", "source", "video_url"):
            if c.get(k):
                urls.append(str(c[k]))
    for ev in cutlist.get("evidence") or []:
        if isinstance(ev, dict) and ev.get("url"):
            urls.append(str(ev["url"]))
    urls.extend(iter_source_urls(cutlist.get("sources")))
    return urls


def _local_mentions_id(local: str, vid: str) -> bool:
    if not local or not vid or len(vid) != 11:
        return False
    return re.search(rf"(?<![A-Za-z0-9_-]){re.escape(vid)}(?![A-Za-z0-9_-])", local) is not None


def check_cutlist_against_reference(
    cutlist: Dict[str, Any],
    candidate: Optional[Dict[str, Any]],
) -> Dict[str, List[str]]:
    """Karina-side 0-token check: do not edit with the structure-reference Short, or copy its wording."""
    errors: List[str] = []
    warnings: List[str] = []
    if not candidate:
        return {"errors": errors, "warnings": warnings}
    ref_id = reference_video_id(candidate)
    if ref_id:
        for url in cutlist_source_urls(cutlist):
            if extract_video_id(url) == ref_id:
                errors.append(
                    f"Cut/source uses reference_short_url id '{ref_id}' — "
                    "참고 쇼츠는 편집 소스로 쓸 수 없음. 유진이 넘긴 독립 원본 소스 2개+만 사용."
                )
                break
        if not any(ref_id in e for e in errors):
            for c in cutlist.get("cuts") or []:
                if isinstance(c, dict) and _local_mentions_id(str(c.get("local") or ""), ref_id):
                    errors.append(
                        f"Cut local file appears to be the reference Short ('{ref_id}' in '{c.get('local')}')"
                    )
                    break
    ref_texts = collect_reference_texts(candidate)
    if ref_texts:
        errors.extend(check_reference_text_overlap(collect_produced_texts(cutlist), ref_texts))
    return {"errors": errors, "warnings": warnings}


def load_sidecar_candidate(reel_dir: Optional[Path]) -> Optional[Dict[str, Any]]:
    if not reel_dir:
        return None
    p = Path(reel_dir) / "candidate.json"
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if isinstance(data, dict) and "cuts" not in data:
        return data
    return None


def check_structure_brief(candidate: Dict[str, Any], *, required: bool) -> List[str]:
    errors: List[str] = []
    brief = candidate.get("structure_brief")
    if not required and not brief:
        return errors
    if not isinstance(brief, dict):
        if required:
            errors.append(
                "Missing required field 'structure_brief' "
                "(need flash_forward 0~1.2s, second_hook 4~5s, payoff_hard_cut last 1~2s)"
            )
        return errors
    for key in STRUCTURE_BRIEF_REQUIRED:
        val = brief.get(key)
        if not (isinstance(val, str) and val.strip()):
            errors.append(f"structure_brief.{key} is required and must be a non-empty string")
    return errors


def parse_datetime_flexible(s: str) -> Optional[datetime]:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


_ID11 = re.compile(r"(?<![A-Za-z0-9_-])([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
_PUBLISH_AT_RE = re.compile(r"publishAt=(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)Z")
_BULLET_RE = re.compile(r"^-\s*(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})")


def _norm_title(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\"'“”‘’]", "", (t or "").split("#")[0])).strip().lower()


def build_reel_index(reels_dir: Optional[Path] = None) -> Dict[str, Any]:
    """reels/<slug>/ -> {track, source_ids}, keyed by posted Shorts ID and by normalised title body."""
    reels_dir = reels_dir or (REPO_ROOT / "reels")
    by_id: Dict[str, Dict[str, Any]] = {}
    by_title: Dict[str, Dict[str, Any]] = {}
    if not reels_dir.is_dir():
        return {"by_id": by_id, "by_title": by_title}
    for d in sorted(reels_dir.iterdir()):
        if not d.is_dir():
            continue
        cls = sorted(d.glob("cutlist*.json"))
        track, srcs = "unknown", set()
        for clp in cls:
            try:
                cl = json.loads(clp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if clp.name == "cutlist.json" or track == "unknown":
                track = (cl.get("track") or track or "unknown").lower()
            for c in cl.get("cuts") or []:
                for k in ("url", "src_file", "local"):
                    if c.get(k):
                        sid = extract_video_id(c[k]) if "http" in str(c[k]) else Path(str(c[k])).stem
                        if _ID11.fullmatch(sid or ""):
                            srcs.add(sid)
            for ev in cl.get("evidence") or []:
                if "youtu" in str(ev.get("url", "")):
                    srcs.add(extract_video_id(ev["url"]))
        info = {"slug": d.name, "track": track, "source_ids": srcs}
        for f in d.glob("yt_video_id*.txt"):
            for tok in _ID11.findall(f.read_text(encoding="utf-8")):
                if re.search(r"[A-Z0-9_-]", tok):
                    by_id[tok] = info
        t = d / "yt_title.txt"
        if t.is_file() and t.read_text(encoding="utf-8").strip():
            by_title[_norm_title(t.read_text(encoding="utf-8"))] = info
    return {"by_id": by_id, "by_title": by_title}


def _parse_idolchu_bullet(line: str, index: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    m = _BULLET_RE.match(line)
    if not m:
        return None
    cols = [c.strip() for c in line.lstrip("- ").split("|")]
    logged_at = parse_datetime_flexible(m.group(1))
    pm = _PUBLISH_AT_RE.search(line)
    date = (parse_datetime_flexible(pm.group(1).replace("T", " ")) + KST_OFFSET) if pm else logged_at
    title = cols[1] if len(cols) > 1 else ""
    plat = " ".join(cols[2:])
    cm = re.search(r"YT\(([^)]+)\)", plat)
    if cm:
        channel = normalize_channel(cm.group(1)) or "idolchu"
    elif re.search(r"\bYT\b", plat):
        channel = "idolchu"
    elif "instagram.com" in plat:
        channel = "ig"
    else:
        channel = "unknown"
    urls = re.findall(r"https?://[^\s|·]+", line)
    vids = {extract_video_id(u) for u in urls if "youtu" in u}
    info = None
    for v in vids:
        info = info or index["by_id"].get(v)
    info = info or index["by_title"].get(_norm_title(title))
    return {
        "date": date,
        "logged_at": logged_at,
        "channel": channel,
        "artist": title.lower(),
        "track": (info or {}).get("track", "unknown"),
        "urls": urls,
        "video_ids": vids | set((info or {}).get("source_ids", set())),
        "reel": (info or {}).get("slug"),
    }


def parse_posted_log(path: Optional[str], reels_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """
    posted_log.md (마크다운 테이블 또는 JSONL/불릿 로그) 유연 파싱.
    기대 컬럼 예시: | date | channel | artist | track | urls |
    """
    if not path or not Path(path).exists():
        return []

    raw = Path(path).read_text(encoding="utf-8")
    # JSON 파일 직접 전달 시
    if path.lower().endswith(".json"):
        data = json.loads(raw)
        return data if isinstance(data, list) else data.get("entries", [])

    entries: List[Dict[str, Any]] = []
    index = build_reel_index(reels_dir)
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or set(stripped) <= {"|", "-", ":", " "}:
            continue

        # idolchu-reels posted_log.md bullet format
        e = _parse_idolchu_bullet(stripped, index)
        if e is not None:
            entries.append(e)
            continue

        # 마크다운 테이블 행 파싱
        if stripped.startswith("|") and stripped.endswith("|"):
            cols = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cols) >= 4 and DATE_RE.search(cols[0]):
                dt = parse_datetime_flexible(DATE_RE.search(cols[0]).group(1))
                urls = re.findall(r"https?://\S+", " ".join(cols))
                entries.append({
                    "date": dt,
                    "channel": cols[1].lower(),
                    "artist": cols[2].lower(),
                    "track": cols[3].lower(),
                    "urls": urls,
                    "video_ids": {extract_video_id(u) for u in urls},
                })
            continue

        # 일반 불릿/텍스트 행 폴백
        dm = DATE_RE.search(stripped)
        if dm:
            dt = parse_datetime_flexible(dm.group(1))
            urls = re.findall(r"https?://\S+", stripped)
            track_m = re.search(r"\b(track[123])\b", stripped, re.IGNORECASE)
            entries.append({
                "date": dt,
                "channel": "unknown",
                "artist": stripped.lower(),
                "track": track_m.group(1).lower() if track_m else "unknown",
                "urls": urls,
                "video_ids": {extract_video_id(u) for u in urls},
            })

    return entries


def recommend_duration(track: str, channel: str, category: str) -> Dict[str, Any]:
    if channel == "fatalk":
        return {"min_sec": 14, "max_sec": 24, "note": "Fatal K 권장 길이 (V3.5 유연 구간)"}
    if track == "track1":
        return {"min_sec": 16, "max_sec": 28, "note": "보컬·감동 서사 권장 길이 (V3.5)"}
    if track == "track2" or category in {"idol_variety", "behind", "narrative", "retro"}:
        return {"min_sec": 14, "max_sec": 28, "note": "아이돌 예능·케미·비하인드 권장 길이 (V3.5)"}
    return {"min_sec": 14, "max_sec": 24, "note": "무대/킬링파트 권장 길이 (V3.5)"}


def validate_sourcing(
    candidate: Dict[str, Any],
    posted_entries: List[Dict[str, Any]],
    channel: Optional[str] = None,
    now: Optional[datetime] = None,
    allow_boy_group: bool = False,
) -> Dict[str, Any]:
    now = now or datetime.now()
    ch = normalize_channel(channel or candidate.get("channel") or "idolchu")
    track = (candidate.get("track") or "").lower()
    category = (candidate.get("category") or "").lower()
    artist = (candidate.get("artist") or "").strip()
    artist_norm = artist.lower()
    title = (candidate.get("title") or "").strip()
    summary = (candidate.get("summary") or "").strip()
    sources = iter_source_urls(candidate.get("sources", []))
    from_cutlist = bool(candidate.get("_from_cutlist"))
    require_v32 = not from_cutlist

    errors: List[str] = []
    warnings: List[str] = []

    # 1. 필수 필드 & 소스 검사 + V3.5 참고/원본 분리 (reference_short_url은 선택, 있으면 혼입 차단)
    if track not in {"track1", "track2", "track3"}:
        errors.append(f"Invalid or missing track: '{track}'")
    if not artist:
        errors.append("Missing artist name")

    unique_src_ids = {extract_video_id(u) for u in sources if u}
    unique_src_ids.discard("")
    if len(unique_src_ids) < 1:
        errors.append("Need at least 1 valid source URL in 'sources'")
    elif len(unique_src_ids) < 2:
        warnings.append(
            "Single source only (1 distinct source): add a 2nd angle/B-roll if available to reduce reused-content risk"
        )

    ref_raw = _raw_reference_url(candidate)
    if require_v32 and not ref_raw:
        warnings.append(
            "Original topic without 'reference_short_url' (allowed in V3.5 for first-mover topics)"
        )
    ref_id = extract_video_id(ref_raw) if ref_raw else ""
    if ref_id and ref_id in unique_src_ids:
        errors.append(
            f"reference_short_url must not appear in sources (mixed reference id '{ref_id}'). "
            "Use independent original sources; the reference Short is structure-only."
        )

    brief_errs = check_structure_brief(candidate, required=require_v32)
    if brief_errs:
        warnings.extend(brief_errs)

    # 2. 타겟·금지 키워드 필터 (윤리/정책 위반만 ERROR, TOP5 등은 WARN)
    combined_text = f"{artist} {title} {summary}".lower()
    for kw in BANNED_KEYWORDS:
        hay = combined_text.replace("비하인드", "") if kw == "비하" else combined_text
        if kw in hay:
            errors.append(f"Banned keyword detected: '{kw}'")
    for kw in ADVISORY_LOW_RETENTION_KEYWORDS:
        if kw in combined_text:
            warnings.append(f"Low-retention format keyword detected (advisory): '{kw}'")

    if not allow_boy_group:
        for bg in DEFAULT_BOY_GROUPS:
            if bg in artist_norm:
                errors.append(f"Boy group filtered out by default policy: '{artist}' (matched '{bg}')")
                break

    if category == "variety" and not candidate.get("is_idol_appearance", True):
        errors.append("Non-idol general variety content is prohibited")
    for hint in GENERAL_VARIETY_ONLY_HINTS:
        if hint.lower() in combined_text and not candidate.get("is_idol_appearance", False):
            warnings.append(f"Verify idol appearance for variety hint: '{hint}'")

    # 3. 신선도 검증 (V3.5: 14일 초과 + 최근 화제 증빙 미비는 WARN — 검색형/역주행/레전드 자체 발굴 허용)
    orig_dt = parse_datetime_flexible(candidate.get("original_date", ""))
    if orig_dt is None:
        warnings.append("Missing or invalid 'original_date' (expected YYYY-MM-DD)")
    else:
        age_days = (now - orig_dt).days
        if age_days > 14:
            buzz = candidate.get("buzz_evidence") or {}
            buzz_url = buzz.get("url", "").strip()
            buzz_views = int(buzz.get("views", 0) or 0)
            buzz_dt = parse_datetime_flexible(buzz.get("date", ""))
            buzz_recent = buzz_dt is not None and (now - buzz_dt).days <= 14

            if not (buzz_url and buzz_views >= 100_000 and buzz_recent):
                warnings.append(
                    f"Classic/older source ({age_days} days old > 14d) without recent 100k buzz_evidence "
                    f"(allowed in V3.5 — ensure strong human story or searchability)"
                )

    # 4. posted_log.md 대조: 동일 Video ID(WARN) + 48시간 동일 인물 중복(ERROR 유지) + 무대 2연속(WARN)
    ch_entries = [
        e for e in posted_entries
        if e.get("channel") in {ch, "unknown", ""}
    ]
    ch_entries_sorted = sorted(
        [e for e in ch_entries if e.get("date") is not None],
        key=lambda x: x["date"],
        reverse=True,
    )

    # 4-1. 동일 클립 URL / Video ID 중복 (V3.5: 풀방송/예능 내 다른 구간 활용 허용을 위해 WARN)
    for entry in posted_entries:
        overlap = unique_src_ids & entry.get("video_ids", set())
        if overlap:
            warnings.append(
                f"Source video ID already appears in posted_log: {sorted(overlap)} "
                "(verify this reel uses a different scene/member)"
            )
            break

    # 4-2. 48시간 내 동일 인물 중복 (동일 채널 기준 — ERROR 유지)
    slot = parse_datetime_flexible(candidate.get("planned_publish_at", "")) or now
    for entry in ch_entries_sorted:
        if artist_norm and artist_norm in entry.get("artist", "") and abs(entry["date"] - slot) < timedelta(hours=48):
            errors.append(
                f"Same artist '{artist}' within 48h of slot {slot.strftime('%Y-%m-%d %H:%M')} on channel '{ch}' "
                f"(other: {entry['date'].strftime('%Y-%m-%d %H:%M')})"
            )
            break

    # 4-3. 무대/직캠(track3) 2편 연속 선정 (V3.5: 시상식 시즌 등 허용을 위해 WARN)
    before_slot = [e for e in ch_entries_sorted if e["date"] <= slot]
    if ch != "fatalk" and track == "track3" and len(before_slot) >= 1:
        recent_tracks = [e.get("track") for e in before_slot[:2]]
        if recent_tracks[0] == "track3":
            warnings.append(
                f"Consecutive track3 on '{ch}': previous post ({before_slot[0].get('reel') or before_slot[0].get('artist', '')[:30]}, "
                f"{before_slot[0]['date'].strftime('%Y-%m-%d %H:%M')}) was also track3 (advisory)."
            )

    return {
        "pass": len(errors) == 0,
        "channel": ch,
        "track": track,
        "artist": artist,
        "recommended_duration": recommend_duration(track, ch, category),
        "error_count": len(errors),
        "errors": errors,
        "warnings": warnings,
    }


def candidate_from_cutlist(cl: Dict[str, Any], reel_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Map our cutlist.json (+ reel dir yt_title.txt) onto the candidate.json fields."""
    title_full = ""
    if reel_dir and (reel_dir / "yt_title.txt").is_file():
        title_full = (reel_dir / "yt_title.txt").read_text(encoding="utf-8").strip()
    tags = re.findall(r"#(\S+)", title_full)
    artist = cl.get("artist") or (tags[-1] if tags else "")
    sources: List[str] = []
    for c in cl.get("cuts") or []:
        if c.get("url") and c["url"] not in sources:
            sources.append(c["url"])
    dates = []
    for ev in cl.get("evidence") or []:
        if ev.get("url") and ev["url"] not in sources:
            sources.append(ev["url"])
        if ev.get("date"):
            dates.append(str(ev["date"])[:10])
    out = {
        "track": cl.get("track", ""),
        "artist": artist,
        "title": title_full.split("#")[0].strip() or cl.get("yt_title", ""),
        "summary": " ".join(re.sub(r"[\[\]]", "", h) for h in cl.get("headline") or []),
        "sources": sources,
        "original_date": cl.get("original_date") or (min(dates) if dates else ""),
        "planned_publish_at": cl.get("planned_publish_at", ""),
        "category": cl.get("category", ""),
        "channel": normalize_channel(cl.get("channel") or cl.get("watermark")),
        "buzz_evidence": cl.get("buzz_evidence") or {},
        "_from_cutlist": True,
    }
    for k in ("reference_short_url", "reference_url", "structure_brief",
              "reference_text", "reference_banner", "reference_subs", "reference_subtitles"):
        if cl.get(k):
            out[k] = cl[k]
    return out


def load_candidate(path: str) -> Dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "cuts" in data:  # a cutlist.json
        return candidate_from_cutlist(data, Path(path).resolve().parent)
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description="Yujin Sourcing Zero-Token Gate (idolchu-reels)")
    parser.add_argument("--candidate", required=True, help="Path to candidate.json (or a cutlist.json)")
    parser.add_argument("--posted-log", default=str(REPO_ROOT / "posted_log.md"), help="Path to posted_log.md or posted_log.json")
    parser.add_argument("--channel", help="Target channel (idolchu | kpopidol | ig | fatalk; aliases ok)")
    parser.add_argument("--allow-boy-group", action="store_true", help="Allow boy group topics (e.g., GD/BigBang)")
    parser.add_argument("--reels-dir", help="reels/ folder used to map posted Shorts -> track + source clip IDs")
    parser.add_argument("--slot", help="Planned publish time 'YYYY-MM-DD HH:MM' KST (overrides candidate planned_publish_at)")
    parser.add_argument("--as-of", help="Evaluate as of 'YYYY-MM-DD HH:MM' KST (ignores log lines logged later)")
    parser.add_argument("--json-out", help="Also write the result JSON here")
    parser.add_argument("--dry-run", action="store_true", help="Print the verdict but always exit 0")
    args = parser.parse_args()

    candidate = load_candidate(args.candidate)
    if args.slot:
        candidate["planned_publish_at"] = args.slot
    posted_entries = parse_posted_log(args.posted_log, Path(args.reels_dir) if args.reels_dir else None)
    now = None
    if args.as_of:
        now = parse_datetime_flexible(args.as_of)
        if now is None:
            parser.error("--as-of must be 'YYYY-MM-DD HH:MM'")
        posted_entries = [e for e in posted_entries if (e.get("logged_at") or e.get("date") or now) <= now]

    result = validate_sourcing(
        candidate=candidate,
        posted_entries=posted_entries,
        channel=args.channel,
        now=now,
        allow_boy_group=args.allow_boy_group,
    )
    result["candidate"] = {k: candidate.get(k) for k in (
        "artist", "title", "track", "original_date", "planned_publish_at",
        "sources", "reference_short_url", "structure_brief",
    ) if k in candidate or k in ("artist", "title", "track", "original_date", "planned_publish_at", "sources")}
    if args.as_of:
        result["as_of"] = args.as_of
    if args.dry_run:
        result["dry_run"] = True
    out = json.dumps(result, ensure_ascii=False, indent=2)
    print(out)
    if args.json_out:
        Path(args.json_out).write_text(out + "\n", encoding="utf-8")
    if args.dry_run:
        return 0
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
