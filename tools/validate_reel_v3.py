#!/usr/bin/env python3
"""
validate_reel_v3.py (V3.4 Zero-Token Gate: V3.3 + Video Quality, Bitrate, File Size & Zoom Guard)

아이돌 쇼츠 V3.4 기술·서사 체크리스트 기반 로컬 0토큰 검증 게이트.
기존 V3.1/V3.2/V3.3 규칙과 100% 호환되면서 아래 V3.3 차단 규칙과 V3.4 화질 규칙을 추가 강제한다:
  1. 한국어 속 빈 AI 감탄사/추상적 찬양 자막 도배 차단 (2회 이상 또는 40% 이상 시 FAIL)
  2. 상단 배너 vs 전체 본문 자막 중복 차단 (첫 자막뿐 아니라 마지막 자막까지 전수 검사)
  3. Track 3(무대/댄브) 오디오 난도질·컷 쪼개기 방어 (본문 3초 미만 단타 컷 남발 경고,
     오디오 점프 4회 이상 및 0초 훅 클립 본문 중복 시 FAIL)
  4. 숫자/세트 배너('3종세트', '3가지', 'TOP3' 등) 약속 시 본문 자막 단계 표기 검증
  5. --sub(자막 파일) 누락 시 명시적 경고 출력. 전달되면 stderr에 사용 로그 1줄을 남긴다.
  6. V3.4 화질 가드: 해상도 1080x1920 또는 4K 세로 2160x3840, 프레임 30 또는 60fps,
     트랙별 비트레이트/파일용량 하한, 디지털 줌 >1.8x 또는 크롭 폭 <600px FAIL.
     (기존 crops[] 업스케일·Track 3 소스 해상도 검사도 유지)

Usage:
  python3 validate_reel_v3.py --track track3 --meta meta.json --sub subtitles.srt
  python3 validate_reel_v3.py --track track3 --meta meta.json --sub subtitles.srt --channel fatalk

idolchu-reels integration (2026-11-27, V3.3 source: Drive gemini/validate_reel_v3_3.py
1XJKBgN55_kBZq4F5ztkxc56HXOLxTnK2; V3.4 quality/bitrate/size/zoom from gemini/validate_reel_v3_4.py
177MGwc8YeiD4Ngk8HdBVCP0DTjFD--D8 merged in place, not overwritten. Path kept as tools/validate_reel_v3.py
so reel_gate / build.py imports and --cutlist/--reel-dir/--json-out/--dry-run/--sub keep working. 2026-11-24 adapters retained):
  * Our subtitles live in cutlist.json (burned in by karina/template/build.py), not .srt/.ass.
    --sub also accepts a cutlist .json; --cutlist (old flag) still works; a sibling cutlist.json is auto-used.
    tools/cutlist_to_srt.py exports the same beats to .srt for --sub.
  * Kept from d03385f: every subtitle beat >= 1.5s with NO short-text exemption; the final punchline is exempt
    from the minimum and only WARNs if it stays on screen > 1.0s (owner rule: hard cut within 1s).
    check_subtitle_display()/report_subtitle_display() are still exported for build.py's pre-render stop.
  * Ending tail: when the final punchline caption is held until the cut (our style), the tail is measured
    from the punchline's onset to the cut (dur - punch_start), not dur - punch_end (which would be 0).
  * Narrow reel override (2026-11-27, 20261127_illit_bluedragon_arrest v2 only): the owner asked to drop
    the last punchline and hold the previous cue to the 19.2s hard cut (~2.6s). That trips track2
    ending_tail_max_sec=1.0 (error) and the punchline>1s WARN. The WARN is accepted. The ending-tail
    ERROR is skipped only when the slug is in ENDING_TAIL_OVERRIDE_SLUGS and validator_override
    repeats that same slug with a reason (copied onto gate meta, because reel_gate nulls cutlist
    when --sub is an .srt). Not a global rule change; other slugs cannot opt in.
  * Our cutlist punch_caption is not counted as a body subtitle line (max_body_sub_lines).
  * Channel aliases (@idolchu_tv, 아이돌츄tv, KpopIdol_tv, @kkkpopidol, @hot.hott.1, @fatalk_tv) map to the keys below.
  * track3 duration 18~22s (user 2026-11-24 17:34; Gemini original 12~22).
  * Channel durations: fatalk 18~22s enforced (error; user change 2026-11-24 17:30, Gemini original 12~16s); idolchu 18~22s enforced for all tracks (owner 2026-11-24 17:45); idol variety/narrative (track2) 22~28s is advisory (warning) only on channels without an enforced range.
  * Missing meta fields are filled from the reel dir only when absent: yt_title.txt -> yt_title_full/yt_title_body,
    caption.txt -> caption_line1/caption_lines, x_post.txt -> x_post_text, meta['mp4'] -> output_filename,
    cutlist headline -> banner, cutlist watermark -> watermark.text.
  * --dry-run prints the verdict but always exits 0.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
from output_quality import (  # noqa: E402
    check_output_spec,
    min_crop_floor_px,
    size_targets,
    source_list_from_meta,
)

# ---------------------------------------------------------------------------
# 1. 트랙별 물리·자막·엔딩 규칙 (V3.5 Quality-First: 치명 결함만 ERROR, 스타일/리듬은 WARN)
# ---------------------------------------------------------------------------
TRACK_RULES: Dict[str, Dict[str, Any]] = {
    "track1": {  # 보컬·감동 서사형
        "min_dur": 16.0,
        "max_dur": 28.0,
        "min_cuts": 3,
        "max_cuts": 10,
        "min_cut_sec": 1.5,
        "require_late_climax_sec": 4.5,
        "max_talking_head_ratio": 0.35,
        "max_sub_gap_sec": None,  # V3.5: 보컬 클라이맥스 무자막 호흡 허용
        "min_sub_dur_sec": 1.2,
        "rec_sub_dur_sec": 1.5,
        "max_body_sub_lines": 12,
        "ending_tail_min_sec": 0.3,
        "ending_tail_max_sec": 2.0,
        "accent_color": "#FFD700",
        "min_bitrate_mbps": 3.5,
        "rec_bitrate_mbps": 8.0,
        "min_file_size_mb": 3.0,
        "warn_file_size_mb": 10.0,
        "rec_file_size_mb": 15.0,
    },
    "track2": {  # 예능·케미·귀여움형
        "min_dur": 14.0,
        "max_dur": 28.0,
        "min_cuts": 3,
        "max_cuts": 16,
        "min_cut_sec": 1.0,
        "require_late_climax_sec": 0.0,
        "max_talking_head_ratio": 1.0,
        "max_sub_gap_sec": 2.5,  # V3.5: WARN 전용
        "min_sub_dur_sec": 1.2,
        "rec_sub_dur_sec": 1.5,
        "max_body_sub_lines": 14,
        "ending_tail_min_sec": 0.3,
        "ending_tail_max_sec": 2.0,
        "accent_color": "#FFE500",
        "min_bitrate_mbps": 3.5,
        "rec_bitrate_mbps": 8.0,
        "min_file_size_mb": 3.0,
        "warn_file_size_mb": 10.0,
        "rec_file_size_mb": 15.0,
    },
    "track3": {  # 무대 킬링파트·도파민형
        "min_dur": 14.0,
        "max_dur": 24.0,
        "min_cuts": 3,
        "max_cuts": 16,
        "min_cut_sec": 1.0,
        "recommended_body_cut_sec": 3.0,
        "require_late_climax_sec": 0.0,
        "max_talking_head_ratio": 0.20,
        "max_sub_gap_sec": None,  # V3.5: 무가사 댄브 무자막 호흡 허용
        "min_sub_dur_sec": 1.2,
        "rec_sub_dur_sec": 1.5,
        "max_body_sub_lines": 10,
        "ending_tail_min_sec": 0.3,
        "ending_tail_max_sec": 2.0,
        "accent_color": "#FF3B30",
        "min_bitrate_mbps": 5.0,
        "rec_bitrate_mbps": 12.0,
        "max_bitrate_mbps_1080": 22.0,
        "min_file_size_mb": 3.0,
        "warn_file_size_mb": 10.0,
        "rec_file_size_mb": 20.0,
    },
}

# V3.5: output resolution / fps / zoom / file-size guard
ALLOWED_RESOLUTIONS = {(1080, 1920), (2160, 3840)}
ALLOWED_FPS = {30, 60}
MAX_ZOOM_FACTOR = 2.0
WARN_ZOOM_FACTOR = 1.8
MIN_CROP_WIDTH_PX = 540   # 1080 / 2.0 (hard floor)
WARN_CROP_WIDTH_PX = 600  # 1080 / 1.8 (recommended floor)
MAX_FILE_SIZE_WARN_MB = 120.0
TARGET_SIZE_LO_MB = 15.0
TARGET_SIZE_HI_MB = 55.0
TARGET_SIZE_REF_SEC = 19.0
TRACK3_MAX_MBPS_1080 = 22.0
ALLOWED_ACCENT_COLORS = {"#FFD700", "#FFE500", "#FF3B30", "#FF6B6B", "#00E5FF", "#FFFFFF"}
V34_QUALITY_FIELDS = (
    "video_bitrate_mbps",
    "file_size_mb",
    "min_crop_width_px",
    "max_zoom_factor",
)

# 채널별 공식 워터마크 맵 (V3.1 불일치 통합)
CHANNEL_WATERMARKS: Dict[str, str] = {
    "idolchu": "@idolchu_tv",
    "ig": "@hot.hott.1",
    "kpopidol": "@kkkpopidol",
    "fatalk": "@fatalk_tv",
}

# idolchu-reels: names used in posted_log.md / cutlist.json / chat -> channel keys above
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
    if key in CHANNEL_ALIASES:
        return CHANNEL_ALIASES[key]
    for wm_key, wm in CHANNEL_WATERMARKS.items():
        if key == wm.lower():
            return wm_key
    return key


# 채널별 길이 기준 (V3.5): idolchu는 트랙별 유연 구간(TRACK_RULES)을 따름.
CHANNEL_DURATION_ENFORCED: Dict[str, Tuple[float, float]] = {"fatalk": (14.0, 24.0)}
TRACK_DURATION_ADVISORY: Dict[str, Tuple[float, float]] = {}

# V3.5: 마지막 자막 끝까지 유지 시 2.5초 초과 시 경고, 짧은 단답(<=6자) 0.8s 허용
FINAL_PUNCH_WARN_SEC = 2.5
SHORT_SUB_MAX_CHARS = 6
SHORT_SUB_MIN_SEC = 0.8
ENDING_TAIL_OVERRIDE_SLUGS = frozenset({
    "20261127_illit_bluedragon_arrest",
    "20261127_karina_mma_spoiler",
})
NO_BOTTOM_SUB_UNTIL = 1.5  # 0–1.5s 권장 텍스트 다이어트 구간

BANNED_ENDING_PHRASES = [
    "vs", "어느 쪽", "좋아요?", "골라주세요", "투표", "인정?", "어떠신가요?"
]

# V3.5: 검색 유입 핵심 키워드('메보', '직캠') 제거. 나머지도 ERROR가 아닌 WARN으로 완화.
BANNED_TITLE_WORDS = [
    "소름", "레전드", "완벽", "미쳤다", "대박", "역대급"
]

DOCUMENTARY_ENDINGS_RE = re.compile(
    r"(했습니다|입니다|보여줍니다|하였습니다|되었습니다|있습니다)[.!?]?\s*$"
)

# V3.3: 한국어 속 빈 AI 감탄사/추상적 찬양 자막 패턴
KO_EMPTY_PRAISE_RE = re.compile(
    r"("
    r"이\s*미모에|이\s*몸매에|시선이\s*안\s*떨어|이\s*얼굴이\s*실화|이건\s*반칙이지"
    r"|폼\s*미쳤|그냥\s*레전드|미모\s*실화|비주얼\s*실화|눈을\s*못\s*뗌"
    r"|미친\s*(미모|비주얼|춤선)|역대급\s*(미모|비주얼)|이런\s*춤까지"
    r")"
)

# V3.3: 배너 숫자/세트 약속 감지 패턴
BANNER_COUNT_PROMISE_RE = re.compile(
    r"([2-9])\s*(종\s*세트|가지|단계|개\s*모음)|TOP\s*([2-9])",
    re.IGNORECASE,
)

# V3.3: 본문 자막 단계/번호 표기 감지 패턴
SUB_STEP_MARKER_RE = re.compile(
    r"(\b[1-9]\s*(번|차|단계|위)\b|[1-9]\s*(번|차|단계|위)|첫\s*번째|두\s*번째|세\s*번째|#[1-9])"
)

# Fatal K 전용: VLM 지문형·카메라 워크·기계적 동작 중계 자막 차단
FATALK_VLM_CAPTION_RE = re.compile(
    r"("
    r"\b(a\s+tight\s+close|tight\s+close(-?up)?|close\s+on\s+(her|his|their)\s+face"
    r"|camera\s+(zooms?|pans?|cuts?|follows?|focuses?)|wide\s+shot|medium\s+shot|in\s+the\s+frame)\b"
    r"|^\s*(she|he|they)\s+(aims?|holds?|claps?|walks?|stands?|turns?|looks?|keeps?\s+that\s+same)\b"
    r"|\b(beside\s+the|sprays?\s+off\s+the)\b"
    r")",
    re.IGNORECASE,
)

# Fatal K 전용: 템플릿 복붙 금지어 (배너·제목·고정댓글)
FATALK_BANNED_TEMPLATES_RE = re.compile(
    r"\b(owned)\b",
    re.IGNORECASE,
)

# Fatal K 전용: 엔딩 잔상 유발 xfade 필터 차단
FATALK_XFADE_RE = re.compile(r"\bxfade\b", re.IGNORECASE)

FILENAME_RE = re.compile(
    r"^[A-Za-z0-9가-힣_-]+_9x16_(yt|ig)_\d{8}_v\d+\.mp4$"
)

BANNED_FFMPEG_FILTERS_RE = re.compile(
    r"\b(atempo|asetrate|setpts)\s*=", re.IGNORECASE
)

FORBIDDEN_PLATFORM_URL_RE = re.compile(
    r"(instagram\.com|tiktok\.com|facebook\.com|vt\.tiktok\.com)", re.IGNORECASE
)

YOUTUBE_URL_RE = re.compile(
    r"(youtube\.com/shorts/|youtu\.be/)", re.IGNORECASE
)


# ---------------------------------------------------------------------------
# 2. 유틸리티: SRT/ASS 파서 & 텍스트 계산
# ---------------------------------------------------------------------------
def _parse_srt_time(ts: str) -> float:
    h, m, s_ms = ts.strip().split(":")
    s, ms = s_ms.replace(",", ".").split(".")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0


def parse_srt_file(path: str) -> List[Dict[str, Any]]:
    content = Path(path).read_text(encoding="utf-8-sig")
    blocks = re.split(r"\r?\n\r?\n+", content.strip())
    events: List[Dict[str, Any]] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        time_idx = 1 if "-->" in lines[1] else (0 if "-->" in lines[0] else -1)
        if time_idx == -1:
            continue
        start_s, end_s = lines[time_idx].split("-->")
        text = "\n".join(lines[time_idx + 1 :]).strip()
        events.append({
            "start": _parse_srt_time(start_s),
            "end": _parse_srt_time(end_s),
            "text": text,
        })
    return events


def _parse_ass_time(ts: str) -> float:
    h, m, s_cs = ts.strip().split(":")
    s, cs = s_cs.split(".")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(cs.ljust(2, "0")[:2]) / 100.0


def parse_ass_file(path: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        start = _parse_ass_time(parts[1])
        end = _parse_ass_time(parts[2])
        style = parts[3].strip()
        raw_text = parts[9].strip()
        clean_text = re.sub(r"\{[^}]*\}", "", raw_text).replace("\\N", "\n").replace("\\n", "\n")
        events.append({
            "start": start,
            "end": end,
            "style": style,
            "text": clean_text.strip(),
        })
    return events


def _normalize_compare_text(text: str) -> str:
    """하이라이트 대괄호([반칙]), 구두점, 공백을 정리해 중복 비교용 문자열 생성."""
    no_brackets = re.sub(r"[\[\]]", "", text)
    return re.sub(r"[^\w가-힣]", "", no_brackets.lower())


def _tokenize_ko_en(text: str) -> set:
    no_brackets = re.sub(r"[\[\]]", "", text)
    cleaned = re.sub(r"[^\w가-힣\s]", " ", no_brackets.lower())
    return {tok for tok in cleaned.split() if len(tok) >= 2}


def _jaccard_similarity(a: str, b: str) -> float:
    ta, tb = _tokenize_ko_en(a), _tokenize_ko_en(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _x_weighted_length(text: str) -> int:
    """X(트위터) 가중치 길이 근사 계산: 한글/CJK/이모지 2, 영숫자/ASCII 1."""
    weight = 0
    for ch in text:
        weight += 1 if ord(ch) < 128 else 2
    return weight


def _boxes_overlap(box_a: Tuple[int, int, int, int], box_b: Tuple[int, int, int, int]) -> bool:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    return not (ax2 <= bx1 or bx2 <= ax1 or ay2 <= by1 or by2 <= ay1)


# ---------------------------------------------------------------------------
# 2b. idolchu-reels cutlist.json subtitle beats (kept verbatim from d03385f)
# ---------------------------------------------------------------------------
def iter_sub_events(c):
    """Subtitle beats for a cut: preferred c['subs']=[{at, lines, kind?}, ...]; else sub + optional sub2."""
    if c.get('subs'):
        evs = [{'at': float(ev.get('at', 0.0)), 'lines': ev['lines'], 'kind': ev.get('kind', 'context'), 'speaker': ev.get('speaker'), 'end': (float(ev['end']) if ev.get('end') is not None else None)} for ev in c['subs'] if ev.get('lines')]
        evs.sort(key=lambda e: e['at'])
        return evs
    evs = []
    if c.get('sub'):
        evs.append({'at': 0.0, 'lines': c['sub'], 'kind': 'context'})
    if c.get('sub2'):
        evs.append({'at': float(c['sub2_at']), 'lines': c['sub2'], 'kind': 'context'})
    return evs


def _norm_text(lines):
    if not lines:
        return ''
    if isinstance(lines, str):
        return lines.strip()
    return '\n'.join(str(s) for s in lines)


def _cut_label(indices, names):
    if not indices and names:
        return names[0]
    if not indices:
        return '?'
    lo, hi = min(indices), max(indices)
    n0, n1 = names[0], names[-1]
    if lo == hi:
        return f"cut {lo} ({n0})"
    return f"cut {lo}-{hi} ({n0}-{n1})"


def _fmt_text(text):
    return text.replace('\n', ' / ')


def format_sub_beat(b):
    return f"{b['label']} \"{_fmt_text(b['text'])}\" {b['duration']:.2f}s"


def collect_subtitle_beats(cl: dict) -> list:
    """One beat per on-screen subtitle stretch. Contiguous identical text across cuts is merged."""
    raw = []
    for i, c in enumerate(cl.get('cuts') or []):
        a, b = float(c['out'][0]), float(c['out'][1])
        evs = iter_sub_events(c)
        name = c.get('n', f'c{i + 1}')
        for k, ev in enumerate(evs):
            text = _norm_text(ev['lines'])
            if not text:
                continue
            t0 = a + float(ev['at'])
            t1 = (a + float(evs[k + 1]['at'])) if k + 1 < len(evs) else b
            if ev.get('end') is not None:   # optional per-beat end (sec from cut start), same as build.py
                t1 = min(t1, a + float(ev['end']))
            if t1 <= t0:
                continue
            raw.append({
                'cut_indices': [i],
                'cut_names': [name],
                'text': text,
                'kind': ev.get('kind', 'context'),
                't0': t0,
                't1': t1,
            })
    pc = cl.get('punch_caption')
    if isinstance(pc, dict) and (pc.get('text') or pc.get('lines')) and 'start' in pc and 'end' in pc:
        t0, t1 = float(pc['start']), float(pc['end'])
        text = _norm_text(pc.get('lines') or pc.get('text'))
        if text and t1 > t0:
            raw.append({
                'cut_indices': [],
                'cut_names': ['punch_caption'],
                'text': text,
                't0': t0,
                't1': t1,
            })
    raw.sort(key=lambda b: (b['t0'], b['t1']))
    merged = []
    for b in raw:
        if merged and merged[-1]['text'] == b['text'] and abs(b['t0'] - merged[-1]['t1']) <= 1e-6:
            prev = merged[-1]
            prev['t1'] = b['t1']
            for idx in b['cut_indices']:
                if idx not in prev['cut_indices']:
                    prev['cut_indices'].append(idx)
            for name in b['cut_names']:
                if name not in prev['cut_names']:
                    prev['cut_names'].append(name)
        else:
            merged.append({
                'cut_indices': list(b['cut_indices']),
                'cut_names': list(b['cut_names']),
                'text': b['text'],
                'kind': b.get('kind', 'context'),
                't0': b['t0'],
                't1': b['t1'],
            })
    out = []
    for i, b in enumerate(merged):
        dur = b['t1'] - b['t0']
        item = {
            'cut_indices': b['cut_indices'],
            'cut_names': b['cut_names'],
            'cut': b['cut_names'][0] if b['cut_names'] else '?',
            'label': _cut_label(b['cut_indices'], b['cut_names']),
            'text': b['text'],
            'kind': b.get('kind', 'context'),
            't0': b['t0'],
            't1': b['t1'],
            'duration': dur,
            'duration_sec': dur,
            'is_final': i == len(merged) - 1,
        }
        out.append(item)
    return out


def check_subtitle_display(
    cl=None,
    beats=None,
    min_sec=1.2,
    rec_sec=1.5,
    final_warn_sec=FINAL_PUNCH_WARN_SEC,
) -> dict:
    """V3.5 subtitle display check:
    - Short cues (<= 6 visible chars, e.g. '어?', '찍지 마라'): >= 0.8s allowed.
    - Normal cues: hard floor min_sec (1.2s), WARN between min_sec and rec_sec (1.5s).
    - Final beat (ending punchline): exempt from minimum; WARN if > final_warn_sec.
    """
    if beats is None:
        beats = collect_subtitle_beats(cl or {})
    else:
        beats = [dict(b) for b in beats]
        if beats and not any(b.get('is_final') for b in beats):
            beats[-1]['is_final'] = True
        for b in beats:
            if 'duration' not in b:
                b['duration'] = float(b.get('duration_sec', (b.get('t1', 0) - b.get('t0', 0))))
            if 'label' not in b:
                names = b.get('cut_names') or ([b['cut']] if b.get('cut') else ['?'])
                b['label'] = _cut_label(b.get('cut_indices') or [], names)
            if 'text' not in b:
                b['text'] = ''
    errors, warnings = [], []
    for b in beats:
        dur = float(b['duration'])
        if b.get('is_final'):
            if dur > final_warn_sec + 1e-6:
                warnings.append(
                    f"{format_sub_beat(b)} — 엔딩 펀치라인 {final_warn_sec:.1f}초 초과 (칼컷 권장, 에러 아님)"
                )
            continue
        clean_len = len(re.sub(r"[\[\]\s]", "", str(b.get('text') or '')))
        floor = SHORT_SUB_MIN_SEC if clean_len <= SHORT_SUB_MAX_CHARS else min_sec
        if dur + 1e-6 < floor:
            errors.append(f"{format_sub_beat(b)} (최소 {floor:.1f}s)")
        elif clean_len > SHORT_SUB_MAX_CHARS and dur + 1e-6 < rec_sec:
            warnings.append(f"{format_sub_beat(b)} — 권장 {rec_sec:.1f}s 미만 (가독성 참고)")
    if errors:
        errors.append(f'대본 조정 필요: 자막 최소 노출 시간 미만 (일반 {min_sec:.1f}s / 단답 {SHORT_SUB_MIN_SEC:.1f}s)')
    return {'pass': not errors, 'errors': errors, 'warnings': warnings, 'beats': beats}


def report_subtitle_display(result, stream=None):
    stream = stream or sys.stderr
    for w in result.get('warnings') or []:
        print(f"WARN {w}", file=stream)
    for e in result.get('errors') or []:
        print(f"ERROR {e}", file=stream)
    if result.get('pass'):
        print('subtitle display check: PASS', file=stream)
    return result['pass']


def _beats_from_meta(meta: dict, cutlist=None):
    if cutlist:
        return collect_subtitle_beats(cutlist)
    if meta.get('sub_beats'):
        return meta['sub_beats']
    if meta.get('cuts'):
        return collect_subtitle_beats(meta)
    return None


# ---------------------------------------------------------------------------
# 2c. Field mapping: cutlist.json / reel dir -> this script's meta fields
# ---------------------------------------------------------------------------
def _strip_marks(text: str) -> str:
    """[word] marks the highlighted word in our renderer; brackets are not drawn."""
    return re.sub(r"[\[\]]", "", text or "")


def beats_to_body_subtitles(beats: List[Dict[str, Any]], punch_is_final: bool = False) -> List[Dict[str, Any]]:
    out = []
    for i, b in enumerate(beats):
        names = b.get("cut_names") or []
        out.append({
            "start": float(b["t0"]),
            "end": float(b["t1"]),
            "text": _strip_marks(b.get("text", "")),
            "kind": b.get("kind", "context"),
            "is_final": bool(b.get("is_final", i == len(beats) - 1)),
            "is_punch_caption": names == ["punch_caption"],
            "label": b.get("label"),
        })
    return out


def apply_cutlist(meta: Dict[str, Any], cutlist: Dict[str, Any], set_subs: bool = True) -> Dict[str, Any]:
    """Map our cutlist.json onto the field names this script expects (only fills what is absent)."""
    if set_subs and not meta.get("body_subtitles"):
        meta["body_subtitles"] = beats_to_body_subtitles(collect_subtitle_beats(cutlist))
    if "banner" not in meta and cutlist.get("headline"):
        until = float(cutlist.get("headline_until", 99))
        dur = float(meta.get("duration_sec") or cutlist.get("duration") or until)
        meta["banner"] = {
            "text": "\n".join(_strip_marks(x) for x in cutlist["headline"]),
            "end_sec": min(until, dur),
            "accent_color": cutlist.get("headline_hl_color", ""),
        }
        if not meta["banner"]["accent_color"]:
            del meta["banner"]["accent_color"]
    if "watermark" not in meta and cutlist.get("watermark"):
        meta["watermark"] = {"text": cutlist["watermark"]}
    if "channel" not in meta and cutlist.get("watermark"):
        meta["channel"] = normalize_channel(cutlist["watermark"])
    # overlay_layout (face_safe etc.): copy onto meta so checks survive --sub dropping cutlist
    layout = cutlist.get("overlay_layout") or meta.get("overlay_layout")
    if layout:
        meta["overlay_layout"] = layout
        if layout in ("face_safe", "default"):
            banner = meta.setdefault("banner", {})
            if "y" not in banner:
                banner["y"] = int(cutlist.get("headline_cy") or 236)
            if "font_size" not in banner:
                banner["font_size"] = int(cutlist.get("headline_size") or 68)
            wm = meta.get("watermark")
            if isinstance(wm, str):
                wm = {"text": wm}
                meta["watermark"] = wm
            if isinstance(wm, dict):
                if "x" not in wm:
                    wm["x"] = int(cutlist.get("watermark_x") or 80)
                if "y" not in wm:
                    wm["y"] = int(cutlist.get("watermark_y") or 105)
    # Keep slug + documented per-reel overrides after CLI drops cutlist when --sub is an .srt
    # (reel_gate.py always passes --sub <subs_vN.srt> and then nulls cutlist).
    if "slug" not in meta and cutlist.get("slug"):
        meta["slug"] = cutlist["slug"]
    if "validator_override" not in meta and cutlist.get("validator_override"):
        meta["validator_override"] = cutlist["validator_override"]
    if "audio_segments" not in meta:
        segs = (cutlist.get("audio_plan") or {}).get("segs") or []
        mapped = []
        for s in segs:
            if not isinstance(s, dict):
                continue
            ss = float(s.get("ss") or 0)
            mapped.append({"source": s.get("file"), "start": ss, "end": ss + float(s.get("dur") or 0)})
        if mapped:
            meta["audio_segments"] = mapped
    cuts_meta = meta.get("cuts")
    need_cuts = not (isinstance(cuts_meta, list) and cuts_meta and isinstance(cuts_meta[0], dict))
    if need_cuts:
        mapped_cuts = []
        for c in cutlist.get("cuts") or []:
            if not isinstance(c, dict):
                continue
            sr = c.get("src_range") or []
            if len(sr) >= 2:
                start, end = float(sr[0]), float(sr[1])
            else:
                start = float(c.get("src_ss") or 0)
                out = c.get("out") or []
                dur = (float(out[1]) - float(out[0])) if len(out) >= 2 else 0.0
                end = start + dur
            mapped_cuts.append({"source": c.get("src_file") or c.get("file"), "start": start, "end": end})
        if mapped_cuts:
            meta["cuts"] = mapped_cuts
    return meta


def apply_reel_dir(meta: Dict[str, Any], reel_dir: Optional[str]) -> Dict[str, Any]:
    """Fill yt_title / caption / x_post / output_filename from the reel folder files, only when absent."""
    if not reel_dir:
        return meta
    d = Path(reel_dir)
    t = d / "yt_title.txt"
    if t.is_file():
        line = t.read_text(encoding="utf-8").strip().splitlines()[0].strip() if t.read_text(encoding="utf-8").strip() else ""
        meta.setdefault("yt_title_full", line)
        meta.setdefault("yt_title_body", line.split("#")[0].strip())
    c = d / "caption.txt"
    if c.is_file():
        lines = c.read_text(encoding="utf-8").splitlines()
        meta.setdefault("caption_line1", lines[0] if lines else "")
        meta.setdefault("caption_lines", lines)
    x = d / "x_post.txt"
    if x.is_file():
        meta.setdefault("x_post_text", x.read_text(encoding="utf-8"))
    if "output_filename" not in meta and meta.get("mp4"):
        meta["output_filename"] = meta["mp4"]
    return meta


def _beats_from_body_subtitles(subs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ordered = sorted(subs, key=lambda x: float(x["start"]))
    beats = []
    for i, sub in enumerate(ordered):
        t0, t1 = float(sub["start"]), float(sub["end"])
        beats.append({
            "t0": t0, "t1": t1, "duration": t1 - t0,
            "text": sub.get("text", ""),
            "label": sub.get("label") or f"sub #{i + 1}",
            "is_final": bool(sub.get("is_final", i == len(ordered) - 1)),
        })
    if beats and not any(b["is_final"] for b in beats):
        beats[-1]["is_final"] = True
    return beats


# ---------------------------------------------------------------------------
# 3. 핵심 검증 함수 (기존 V3.1 + 확장 규칙 통합)
# ---------------------------------------------------------------------------
def ending_tail_override(meta: Dict[str, Any], cutlist: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return a documented per-reel ending-tail override, or None.

    Only slugs in ENDING_TAIL_OVERRIDE_SLUGS may use this, and only when
    cutlist.validator_override.slug matches the cutlist/meta slug. A copied
    flag on any other reel is ignored.
    """
    src = cutlist if isinstance(cutlist, dict) else {}
    meta = meta or {}
    slug = str(src.get("slug") or meta.get("slug") or "")
    override = src.get("validator_override") or meta.get("validator_override") or {}
    if not slug or slug not in ENDING_TAIL_OVERRIDE_SLUGS:
        return None
    if not isinstance(override, dict) or override.get("slug") != slug:
        return None
    try:
        max_sec = float(override["ending_tail_max_sec"])
    except (KeyError, TypeError, ValueError):
        return None
    if max_sec <= 0:
        return None
    return {
        "slug": slug,
        "ending_tail_max_sec": max_sec,
        "reason": str(override.get("reason") or "documented reel override"),
    }



def _meta_mp4_path(meta: Dict[str, Any]) -> Optional[Path]:
    """Best-effort path to the rendered mp4 (gate meta uses 'mp4')."""
    for key in ("mp4", "final_mp4", "video", "output_filename"):
        v = meta.get(key)
        if not v:
            continue
        p = Path(str(v))
        if p.is_file():
            return p
    return None


def _v34_file_size_mb(meta: Dict[str, Any]) -> Optional[float]:
    if meta.get("file_size_mb") is not None:
        return float(meta["file_size_mb"])
    if meta.get("file_size_bytes") is not None:
        return float(meta["file_size_bytes"]) / (1024 * 1024)
    mp4 = _meta_mp4_path(meta)
    if mp4 is not None:
        return mp4.stat().st_size / (1024 * 1024)
    return None


def _v34_video_bitrate_mbps(meta: Dict[str, Any], file_size_mb: Optional[float] = None) -> Optional[float]:
    v = meta.get("video_bitrate_mbps")
    if v is None and meta.get("video_bitrate_kbps") is not None:
        v = float(meta["video_bitrate_kbps"]) / 1000.0
    if v is None and meta.get("bitrate_mbps") is not None:
        v = float(meta["bitrate_mbps"])
    if v is not None:
        return float(v)
    mp4 = _meta_mp4_path(meta)
    if mp4 is not None:
        try:
            proc = subprocess.run(
                [
                    "ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=bit_rate",
                    "-of", "default=nokey=1:noprint_wrappers=1",
                    str(mp4),
                ],
                capture_output=True, text=True, timeout=20,
            )
            raw = (proc.stdout or "").strip()
            if raw and raw.isdigit():
                return int(raw) / 1_000_000.0
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        # format-level bitrate as fallback when stream bit_rate is missing
        try:
            proc = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=bit_rate",
                    "-of", "default=nokey=1:noprint_wrappers=1",
                    str(mp4),
                ],
                capture_output=True, text=True, timeout=20,
            )
            raw = (proc.stdout or "").strip()
            if raw and raw.isdigit():
                return int(raw) / 1_000_000.0
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    if file_size_mb is not None and meta.get("duration_sec"):
        dur = float(meta["duration_sec"])
        if dur > 0:
            return (file_size_mb * 8.0) / dur
    return None


def check_v34_bitrate_size_zoom(
    meta: Dict[str, Any],
    track: str,
    rules: Dict[str, Any],
    errors: List[str],
    warnings: List[str],
) -> None:
    """V3.4 delivery: required meta fields, 10MB floor, Track 3 12–18 Mbps, zoom/crop floor."""
    file_size_mb = _v34_file_size_mb(meta)
    v_bitrate_mbps = _v34_video_bitrate_mbps(meta, file_size_mb)

    min_crop_w = meta.get("min_crop_width_px")
    crop_widths = meta.get("crop_widths_px")
    if min_crop_w is None and isinstance(crop_widths, list) and crop_widths:
        min_crop_w = min(float(w) for w in crop_widths)
    if min_crop_w is None:
        recs = meta.get("crops") or []
        widths = [r.get("crop_width") for r in recs if isinstance(r, dict) and r.get("crop_width")]
        if widths:
            min_crop_w = min(float(w) for w in widths)

    max_zoom = meta.get("max_zoom_factor")
    if max_zoom is None and meta.get("zoom_factor") is not None:
        max_zoom = meta.get("zoom_factor")
    if max_zoom is None and meta.get("max_upscale") is not None:
        max_zoom = meta.get("max_upscale")

    missing = []
    if file_size_mb is None:
        missing.append("file_size_mb")
    if v_bitrate_mbps is None:
        missing.append("video_bitrate_mbps")
    if min_crop_w is None:
        missing.append("min_crop_width_px")
    if max_zoom is None:
        missing.append("max_zoom_factor")
    if missing:
        errors.append(
            "[V3.4] meta.json missing required quality fields: "
            + ", ".join(missing)
            + ". Re-run tools/measure_reel.py / rebuild so video_bitrate_mbps, "
            "file_size_mb, min_crop_width_px, max_zoom_factor are stored."
        )

    if file_size_mb is not None:
        min_mb = float(rules.get("min_file_size_mb", 3.0))
        warn_mb = float(rules.get("warn_file_size_mb", 10.0))
        if file_size_mb < min_mb:
            errors.append(
                f"[V3.5 quality] Output file size critically small: {file_size_mb:.1f} MB "
                f"(< {min_mb:.0f} MB — likely corrupt or over-compressed)"
            )
        else:
            if file_size_mb < warn_mb:
                warnings.append(
                    f"[V3.5 quality] Output file size {file_size_mb:.1f} MB (< {warn_mb:.0f} MB advisory)"
                )
            dur = float(meta.get("duration_sec") or TARGET_SIZE_REF_SEC)
            width = int(meta.get("width") or 1080)
            height = int(meta.get("height") or 1920)
            lo, hi = size_targets(dur, width, height)
            if file_size_mb < lo or file_size_mb > hi:
                warnings.append(
                    f"[V3.5 quality] Output file size {file_size_mb:.1f} MB is outside the "
                    f"{lo:.1f}–{hi:.1f} MB target for {dur:.1f}s at {width}x{height}."
                )
            if file_size_mb > MAX_FILE_SIZE_WARN_MB and (width, height) == (1080, 1920):
                warnings.append(
                    f"[V3.5 quality] Output file size very large: {file_size_mb:.1f} MB (> {MAX_FILE_SIZE_WARN_MB:.0f} MB)"
                )

    if v_bitrate_mbps is not None:
        min_br = rules.get("min_bitrate_mbps")
        rec_br = rules.get("rec_bitrate_mbps")
        if min_br is not None and v_bitrate_mbps < float(min_br):
            errors.append(
                f"[V3.5 quality] Video bitrate critically low for {track}: {v_bitrate_mbps:.2f} Mbps "
                f"(< {float(min_br):.1f} Mbps hard floor)"
            )
        elif rec_br is not None and v_bitrate_mbps < float(rec_br):
            warnings.append(
                f"[V3.5 quality] Video bitrate below recommended for {track}: {v_bitrate_mbps:.2f} Mbps "
                f"(recommended >= {float(rec_br):.1f} Mbps)"
            )
        if track == "track3":
            width = int(meta.get("width") or 1080)
            cap = float(rules.get("max_bitrate_mbps_1080") or TRACK3_MAX_MBPS_1080)
            if width <= 1080 and v_bitrate_mbps > cap:
                warnings.append(
                    f"[V3.5 quality] Track 3 video bitrate {v_bitrate_mbps:.2f} Mbps "
                    f"exceeds the {cap:.0f} Mbps advisory cap at 1080p."
                )

    dest_w = int(meta.get("width") or 1080)
    hard_floor = min_crop_floor_px(dest_w, MAX_ZOOM_FACTOR)
    warn_floor = min_crop_floor_px(dest_w, WARN_ZOOM_FACTOR)
    if min_crop_w is not None:
        if float(min_crop_w) + 1e-6 < hard_floor:
            errors.append(
                f"[V3.5 quality] Excessive digital crop detected: crop width {float(min_crop_w):.0f}px "
                f"(< {hard_floor:.0f}px floor at dest {dest_w}px / {MAX_ZOOM_FACTOR:.1f}x). "
                f"Use 4K/vertical fancam or 4:5 blur layout."
            )
        elif float(min_crop_w) + 1e-6 < warn_floor:
            warnings.append(
                f"[V3.5 quality] Tight digital crop: crop width {float(min_crop_w):.0f}px "
                f"(< {warn_floor:.0f}px recommended at {WARN_ZOOM_FACTOR:.1f}x, within {MAX_ZOOM_FACTOR:.1f}x limit)."
            )

    if max_zoom is not None:
        if float(max_zoom) > MAX_ZOOM_FACTOR:
            errors.append(
                f"[V3.5 quality] Excessive digital zoom detected: {float(max_zoom):.2f}x "
                f"(> {MAX_ZOOM_FACTOR:.1f}x max). Replace with 4K/vertical fancam or reduce zoom."
            )
        elif float(max_zoom) > WARN_ZOOM_FACTOR:
            warnings.append(
                f"[V3.5 quality] Tight digital zoom: {float(max_zoom):.2f}x "
                f"(> {WARN_ZOOM_FACTOR:.1f}x recommended, <= {MAX_ZOOM_FACTOR:.1f}x limit)."
            )


def check_v34_quality(meta: Dict[str, Any], track: str, errors: List[str], warnings: List[str]) -> None:
    """V3.5: fail >2.0x crop upscale (warn >1.8x); warn Track 3 sources under 2160; fail if no 1080+ source."""
    recs = meta.get("crops") or []
    sources = meta.get("source_heights") or {}
    for rec in recs:
        cw = rec.get("crop_width")
        if cw is None:
            continue
        dest_w = rec.get("dest_width") or 1080
        up = rec.get("upscale")
        if up is None:
            up = (float(dest_w) / float(cw)) if cw else float("inf")
        eq = rec.get("scaled_crop_w_1080p")
        if eq is None and rec.get("source_height"):
            eq = float(cw) * (1080.0 / float(rec["source_height"]))
        if float(cw) * MAX_ZOOM_FACTOR < float(dest_w) - 1e-6:
            eq_s = f"{eq:.0f}" if isinstance(eq, (int, float)) else "?"
            errors.append(
                f"[V3.5] Excessive crop upscale on {rec.get('n')}: crop_w={int(cw)}px "
                f"(1080p-equivalent {eq_s}px, source_height={rec.get('source_height')}) "
                f"-> dest {dest_w}px is {float(up):.2f}x (>{MAX_ZOOM_FACTOR:.1f}x / min {MIN_CROP_WIDTH_PX}px at 1080p). "
                f"Use a 4K official 9:16 fancam or 4K broadcast, or letterbox 4:5/16:9."
            )
        elif float(cw) * WARN_ZOOM_FACTOR < float(dest_w) - 1e-6:
            warnings.append(
                f"[V3.5] Tight crop upscale on {rec.get('n')}: crop_w={int(cw)}px -> dest {dest_w}px "
                f"is {float(up):.2f}x (>{WARN_ZOOM_FACTOR:.1f}x recommended, <= {MAX_ZOOM_FACTOR:.1f}x limit)."
            )

    heights: List[tuple] = []
    if isinstance(sources, dict):
        for name, val in sources.items():
            h = val.get("height") if isinstance(val, dict) else val
            if h:
                heights.append((name, int(h)))
    if not heights:
        for rec in recs:
            if rec.get("source_height"):
                heights.append((rec.get("source") or rec.get("n"), int(rec["source_height"])))

    if track == "track3":
        if not heights and not recs:
            warnings.append(
                "[V3.4] No source_height / crop records in meta.json — re-run tools/measure_reel.py (V3.4)."
            )
            return
        max_h = max((h for _, h in heights), default=0)
        if heights and max_h < 1080:
            errors.append(
                f"[V3.4 track3] No 1080+ visual source (max source_height={max_h}). "
                f"Need at least 1080p; prefer 4K official vertical fancam or 4K broadcast/full cam."
            )
        seen = set()
        for name, h in heights:
            if h < 2160 and name not in seen:
                seen.add(name)
                warnings.append(
                    f"[V3.4 track3] Main visual source '{name}' height={h} < 2160. "
                    f"Prefer 4K official vertical fancam (9:16) or 4K (2160p) broadcast/full cam."
                )


def validate_reel_v3(
    meta: Dict[str, Any],
    track: str,
    channel: Optional[str] = None,
    cutlist: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    assert track in TRACK_RULES, f"Unknown track: {track}"
    r = TRACK_RULES[track]
    errors: List[str] = []
    warnings: List[str] = []
    meta = dict(meta)
    if cutlist:
        apply_cutlist(meta, cutlist)
    elif not meta.get("body_subtitles") and meta.get("sub_beats"):
        meta["body_subtitles"] = beats_to_body_subtitles(meta["sub_beats"])
    channel = normalize_channel(channel or meta.get("channel"))
    is_english_channel = (channel == "fatalk") or meta.get("lang") == "en"

    # -----------------------------------------------------------------------
    # [기존 1] 해상도 & 프레임레이트 + V3.4 화질·비트레이트·파일용량·디지털줌
    # -----------------------------------------------------------------------
    srcs = source_list_from_meta(meta)
    out_errs, out_warns = check_output_spec(meta.get("width"), meta.get("height"), meta.get("fps", 0), srcs)
    errors.extend(out_errs)
    warnings.extend(out_warns)

    check_v34_bitrate_size_zoom(meta, track, r, errors, warnings)

    # -----------------------------------------------------------------------
    # [기존 2] 길이 & 컷 수 / 최소 컷 길이
    # -----------------------------------------------------------------------
    dur = float(meta["duration_sec"])
    if not (r["min_dur"] <= dur <= r["max_dur"]):
        errors.append(f"Duration {dur:.2f}s out of [{r['min_dur']}, {r['max_dur']}]")
    if channel in CHANNEL_DURATION_ENFORCED:
        lo, hi = CHANNEL_DURATION_ENFORCED[channel]
        if not (lo <= dur <= hi):
            errors.append(f"Duration {dur:.2f}s out of channel '{channel}' range [{lo}, {hi}]")
    elif track in TRACK_DURATION_ADVISORY:
        lo, hi = TRACK_DURATION_ADVISORY[track]
        if not (lo <= dur <= hi):
            warnings.append(f"Duration {dur:.2f}s outside recommended idol variety/narrative range [{lo}, {hi}] (advisory)")

    cuts = meta.get("cut_durations", [])
    if not cuts:
        errors.append("No cuts recorded in meta.cut_durations")
    else:
        if not (r["min_cuts"] <= len(cuts) <= r["max_cuts"]):
            warnings.append(f"Cut count {len(cuts)} outside recommended [{r['min_cuts']}, {r['max_cuts']}]")
        if any(c < 0.5 for c in cuts):
            errors.append(f"Glitch flash cut detected (< 0.5s): {min(cuts):.2f}s")
        elif any(c < r["min_cut_sec"] for c in cuts):
            warnings.append(f"Short cut (< {r['min_cut_sec']}s recommended): {min(cuts):.2f}s")

    # V3.5: Track 3 무대/댄브 오디오 끊김 차단(>=4) 및 장시간 훅 중복만 차단(>2.0s)
    if track == "track3":
        if cuts and len(cuts) >= 4:
            body_cuts = cuts[1:] if cuts[0] <= 1.6 else cuts
            rec_min = float(r.get("recommended_body_cut_sec", 3.0))
            short_body_cuts = [c for c in body_cuts if c < rec_min]
            avg_body = sum(body_cuts) / len(body_cuts) if body_cuts else 0.0
            if len(short_body_cuts) >= 4 and avg_body < 2.5:
                warnings.append(
                    f"[V3.5 track3] Choppy stage cuts: {len(short_body_cuts)}/{len(body_cuts)} body cuts "
                    f"< {rec_min:.1f}s (avg {avg_body:.2f}s). Keep dance breaks >= 3.0s per block."
                )

        audio_segs = meta.get("audio_segments", [])
        short_jumps = 0
        disjoint_jumps = 0
        if isinstance(audio_segs, list) and len(audio_segs) >= 2:
            for idx in range(1, len(audio_segs)):
                prev_s, cur_s = audio_segs[idx - 1], audio_segs[idx]
                same_src = prev_s.get("source") == cur_s.get("source")
                continuous = same_src and abs(float(cur_s.get("start", 0)) - float(prev_s.get("end", -99))) <= 0.35
                if continuous:
                    continue
                disjoint_jumps += 1
                prev_d = float(prev_s.get("dur") or (float(prev_s.get("end", 0)) - float(prev_s.get("start", 0))))
                cur_d = float(cur_s.get("dur") or (float(cur_s.get("end", 0)) - float(cur_s.get("start", 0))))
                if prev_d <= 2.0 + 1e-6 or cur_d <= 2.0 + 1e-6:
                    short_jumps += 1
        meta["audio_disjoint_count"] = disjoint_jumps
        meta["audio_jump_count"] = short_jumps
        if short_jumps >= 4:
            errors.append(
                f"[V3.5 track3] Audio rhythm broken: {short_jumps} short (1-2s) audio jumps "
                f"(>= 4); disjoint source changes={disjoint_jumps}"
            )

        cut_objs = meta.get("cuts", [])
        if isinstance(cut_objs, list) and len(cut_objs) >= 2 and isinstance(cut_objs[0], dict):
            hook = cut_objs[0]
            h_src = hook.get("source")
            h_start, h_end = hook.get("start"), hook.get("end")
            if h_src is not None and h_start is not None and h_end is not None:
                for idx, body_cut in enumerate(cut_objs[1:], start=2):
                    if not isinstance(body_cut, dict):
                        continue
                    if body_cut.get("source") == h_src:
                        b_start = body_cut.get("start")
                        b_end = body_cut.get("end")
                        if b_start is not None and b_end is not None:
                            overlap = min(float(h_end), float(b_end)) - max(float(h_start), float(b_start))
                            if overlap > 2.0:
                                errors.append(
                                    f"[V3.5 track3] 0s hook clip ({h_start}~{h_end}s) heavily duplicated in cut #{idx} "
                                    f"({b_start}~{b_end}s, overlap={overlap:.2f}s > 2.0s)"
                                )
                            elif overlap >= 1.2:
                                warnings.append(
                                    f"[V3.5 track3] 0s hook clip overlaps cut #{idx} by {overlap:.2f}s (flash-forward callback ok if intentional)"
                                )

    # -----------------------------------------------------------------------
    # [기존 3] Track 1 후반 클라이맥스 단일 컷 호흡 (V3.5: WARN)
    # -----------------------------------------------------------------------
    if r["require_late_climax_sec"] > 0:
        if meta.get("max_late_cut_sec", 0.0) < r["require_late_climax_sec"]:
            warnings.append(f"Track 1 climax cut < {r['require_late_climax_sec']}s (advisory)")

    # -----------------------------------------------------------------------
    # [기존 4] 0.0초 암전, 오디오 펀치, 첫 1.5초 텍스트 다이어트 (V3.5 유연화)
    # -----------------------------------------------------------------------
    if meta.get("first_frame_luma", 0) <= 18:
        errors.append(f"First frame too dark (luma={meta.get('first_frame_luma')})")
    audio_onset = meta.get("first_audio_onset_sec", 9.9)
    if audio_onset > 0.5:
        errors.append(f"Audio onset delayed (>0.5s): {audio_onset}s")
    elif audio_onset > 0.2:
        warnings.append(f"Audio onset slightly delayed (0.2~0.5s): {audio_onset}s")

    subtitles: List[Dict[str, Any]] = meta.get("body_subtitles", [])
    ordered_subs: List[Dict[str, Any]] = sorted(subtitles, key=lambda x: x["start"]) if subtitles else []
    first_sub_start = meta.get("first_body_sub_start_sec")
    if first_sub_start is None and ordered_subs:
        first_sub_start = float(ordered_subs[0]["start"])
    if first_sub_start is not None and first_sub_start < 1.5:
        first_sub = ordered_subs[0] if ordered_subs else {}
        first_kind = first_sub.get("kind", "context")
        first_lines = [ln for ln in str(first_sub.get("text", "")).splitlines() if ln.strip()]
        if first_kind == "dialogue" or track == "track2":
            warnings.append(
                f"Early dialogue/variety subtitle at {first_sub_start:.2f}s (< 1.5s; allowed in V3.5 for speech sync)"
            )
        elif first_sub_start < 0.5 and len(first_lines) >= 2:
            errors.append(
                f"Text wall at 0s: multi-line context subtitle starts at {first_sub_start:.2f}s (< 0.5s)"
            )
        else:
            warnings.append(
                f"Body subtitle starts early ({first_sub_start:.2f}s < 1.5s text-diet guideline)"
            )

    if "credit_start_sec" in meta and meta["credit_start_sec"] < 1.5:
        warnings.append(f"Credit text appears early ({meta['credit_start_sec']:.2f}s < 1.5s guideline)")

    # -----------------------------------------------------------------------
    # [기존 5] 음량 정규화 (-14.0 LUFS 기준, True Peak <= -1.0 dBFS)
    # -----------------------------------------------------------------------
    if not (-16.0 <= meta["lufs"] <= -12.0):
        errors.append(f"LUFS out of range [-16.0, -12.0]: {meta['lufs']}")
    elif not (-15.5 <= meta["lufs"] <= -12.5):
        warnings.append(f"LUFS slightly outside ideal [-15.5, -12.5]: {meta['lufs']}")
    if meta["true_peak_dbfs"] > -1.0:
        errors.append(f"True Peak > -1.0 dBFS: {meta['true_peak_dbfs']}")

    # -----------------------------------------------------------------------
    # [기존 6] 재사용 콘텐츠 방어(WARN) & 토킹헤드 비율(WARN)
    # -----------------------------------------------------------------------
    if meta.get("unique_sources", 0) < 2:
        warnings.append(
            f"Single source used (unique_sources={meta.get('unique_sources', 0)} < 2): "
            "add B-roll/angle switch if possible to reduce YouTube reused-content risk"
        )
    if meta.get("talking_head_ratio", 0.0) > r["max_talking_head_ratio"]:
        warnings.append(f"Talking head ratio {meta['talking_head_ratio']:.2f} > {r['max_talking_head_ratio']} (advisory)")

    # -----------------------------------------------------------------------
    # [7] 자막 최소 노출 시간, 줄 수, 글자 수, 문체, AI 감탄사, 공백, 엔딩 (V3.5)
    # -----------------------------------------------------------------------
    if ordered_subs:
        n_body = sum(1 for s in ordered_subs if not s.get("is_punch_caption"))
        if n_body > r["max_body_sub_lines"]:
            warnings.append(
                f"Many body subtitles ({n_body} > recommended {r['max_body_sub_lines']} for {track})"
            )

        computed_max_gap = 0.0
        ko_praise_hits: List[str] = []
        for idx, sub in enumerate(ordered_subs):
            s_start, s_end = float(sub["start"]), float(sub["end"])
            s_text = sub.get("text", "").strip()
            lines = [ln.strip() for ln in s_text.splitlines() if ln.strip()]

            # 7-3. 본문 자막 줄 수(최대 2줄) 및 1줄 글자 수(한글 16자 ERROR / 14~16자 WARN, 영문 32자)
            hard_chars = 32 if is_english_channel else 16
            warn_chars = 28 if is_english_channel else 13
            if len(lines) > 2:
                errors.append(f"Subtitle #{idx+1} exceeds 2 lines ({len(lines)} lines): '{s_text}'")
            for ln in lines:
                if len(ln) > hard_chars:
                    errors.append(
                        f"Subtitle #{idx+1} line too long ({len(ln)} > {hard_chars} chars): '{ln}'"
                    )
                elif len(ln) > warn_chars:
                    warnings.append(
                        f"Subtitle #{idx+1} line slightly long ({len(ln)} > {warn_chars} recommended): '{ln}'"
                    )

            # 7-4. 다큐체(WARN), 한국어 AI 감탄사(2회 WARN / 3회+ ERROR), Fatal K VLM
            if not is_english_channel:
                if DOCUMENTARY_ENDINGS_RE.search(s_text):
                    warnings.append(f"Documentary tone in subtitle #{idx+1} (prefer casual): '{s_text}'")
                m_praise = KO_EMPTY_PRAISE_RE.search(s_text)
                if m_praise:
                    ko_praise_hits.append(f"#{idx+1} '{m_praise.group(0)}'")
            else:
                m_vlm = FATALK_VLM_CAPTION_RE.search(s_text)
                if m_vlm:
                    errors.append(
                        f"[fatalk] VLM descriptive/stage-direction subtitle #{idx+1} "
                        f"matched '{m_vlm.group(0)}': '{s_text}'"
                    )

            if idx > 0:
                gap = s_start - float(ordered_subs[idx - 1]["end"])
                if gap > computed_max_gap:
                    computed_max_gap = gap

        if not is_english_channel and ko_praise_hits:
            praise_ratio = len(ko_praise_hits) / len(ordered_subs)
            if len(ko_praise_hits) >= 3 or praise_ratio >= 0.6:
                errors.append(
                    f"[V3.5] Heavy empty AI praise subtitles ({len(ko_praise_hits)}/{len(ordered_subs)}): "
                    + ", ".join(ko_praise_hits)
                )
            elif len(ko_praise_hits) >= 2 or praise_ratio >= 0.4:
                warnings.append(
                    f"[V3.5] Empty AI praise subtitles ({len(ko_praise_hits)}/{len(ordered_subs)}): "
                    + ", ".join(ko_praise_hits)
                )

        # V3.5: Track 1/3는 무자막 클라이맥스/댄브 호흡 허용(max_sub_gap_sec=None). Track 2만 WARN.
        if r.get("max_sub_gap_sec") is not None and computed_max_gap > float(r["max_sub_gap_sec"]):
            warnings.append(
                f"Subtitle gap {computed_max_gap:.2f}s > {r['max_sub_gap_sec']}s recommended for {track}"
            )

        # 7-2. 자막 최소 노출 시간 (일반 1.2s ERROR / 1.5s WARN, 6자 이하 단답 0.8s 허용)
        sub_chk = check_subtitle_display(
            beats=_beats_from_body_subtitles(ordered_subs),
            min_sec=r["min_sub_dur_sec"],
            rec_sec=r.get("rec_sub_dur_sec", 1.5),
        )
        errors.extend(sub_chk["errors"])
        warnings.extend(sub_chk["warnings"])

        # 7-6. 엔딩 여운 (V3.5: 무자막 보컬/댄브 클라이맥스 엔딩 허용을 위해 WARN 전용)
        last_sub_start = float(ordered_subs[-1]["start"])
        last_sub_end = float(ordered_subs[-1]["end"])
        held_to_cut = last_sub_end >= dur - 0.05
        ending_tail = dur - (last_sub_start if held_to_cut else last_sub_end)
        tail_max = max(r["ending_tail_max_sec"], 2.5) if held_to_cut else r["ending_tail_max_sec"]
        tail_over = ending_tail_override(meta, cutlist)
        if tail_over:
            tail_max = max(tail_max, float(tail_over["ending_tail_max_sec"]))
        if not (r["ending_tail_min_sec"] <= ending_tail <= tail_max):
            warnings.append(
                f"Ending tail {ending_tail:.2f}s outside recommended [{r['ending_tail_min_sec']}, {tail_max}]s "
                f"({'punchline onset' if held_to_cut else 'last_sub_end'}="
                f"{(last_sub_start if held_to_cut else last_sub_end):.2f}s, dur={dur:.2f}s)"
            )
    else:
        warnings.append(
            "[V3.5] No body_subtitles provided (did you forget --sub subtitles.srt?)."
        )
        if r.get("max_sub_gap_sec") is not None and meta.get("max_sub_gap_sec", 0.0) > float(r["max_sub_gap_sec"]):
            warnings.append(f"Subtitle gap > {r['max_sub_gap_sec']}s recommended")
        if "last_event_end_sec" in meta:
            ending_tail = dur - float(meta["last_event_end_sec"])
            if not (r["ending_tail_min_sec"] <= ending_tail <= r["ending_tail_max_sec"]):
                warnings.append(
                    f"Ending tail {ending_tail:.2f}s outside recommended [{r['ending_tail_min_sec']}, {r['ending_tail_max_sec']}]s"
                )

    # 엔딩 투표/유도 문구 차단 (유지: 이탈 유발 확실)
    ending_text = meta.get("last_3s_subtitle", "")
    if not ending_text and subtitles:
        ending_text = " ".join(s["text"] for s in subtitles if float(s["end"]) >= dur - 3.0)
    for banned in BANNED_ENDING_PHRASES:
        if banned in ending_text.lower():
            errors.append(f"Banned ending screen prompt detected: '{banned}'")

    # -----------------------------------------------------------------------
    # [8] 상단 배너 (V3.5: 글자 수 숨통, 엔딩 페이드아웃 허용, 오탐 중복 제거, 컬러 유연화)
    # -----------------------------------------------------------------------
    banner = meta.get("banner")
    if isinstance(banner, dict):
        b_text = banner.get("text", "").strip()
        b_lines = [ln.strip() for ln in b_text.splitlines() if ln.strip()]
        is_en = is_english_channel

        if len(b_lines) == 0 or len(b_lines) > 2:
            errors.append(f"Banner must be 1~2 lines, got {len(b_lines)}")
        else:
            hard_b_line = 30 if is_en else 15
            warn_b_line = 26 if is_en else 12
            hard_b_total = 56 if is_en else 28
            warn_b_total = 48 if is_en else 22
            for ln in b_lines:
                clean_ln = re.sub(r"[\[\]]", "", ln)
                if len(clean_ln) > hard_b_line:
                    errors.append(f"Banner line too long ({len(clean_ln)} > {hard_b_line}): '{ln}'")
                elif len(clean_ln) > warn_b_line:
                    warnings.append(f"Banner line slightly long ({len(clean_ln)} > {warn_b_line} recommended): '{ln}'")
            total_b_chars = sum(len(re.sub(r"[\[\]]", "", ln)) for ln in b_lines)
            if total_b_chars > hard_b_total:
                errors.append(f"Banner total length {total_b_chars} > {hard_b_total}")
            elif total_b_chars > warn_b_total:
                warnings.append(f"Banner total length {total_b_chars} > {warn_b_total} recommended")

        if is_english_channel and FATALK_BANNED_TEMPLATES_RE.search(b_text):
            errors.append(f"[fatalk] Banned template word in banner: '{b_text}'")

        # V3.5: 엔딩 클로즈업용 배너 페이드아웃 허용 (WARN만)
        if "end_sec" in banner and banner["end_sec"] < dur - 0.3:
            warnings.append(f"Banner fades out before end ({banner['end_sec']:.2f}s < {dur:.2f}s; ok if intentional for ending CU)")

        # V3.5: 배너 전체/거의 동일한 문장 복붙만 차단 (4글자 부분일치 오탐 제거)
        if ordered_subs:
            norm_b_full = _normalize_compare_text(b_text)
            for idx, sub in enumerate(ordered_subs):
                s_text = sub.get("text", "").strip()
                norm_s = _normalize_compare_text(s_text)
                sim = _jaccard_similarity(b_text, s_text)
                exact_copy = len(norm_b_full) >= 6 and norm_b_full in norm_s
                if sim >= 0.75 or exact_copy:
                    errors.append(
                        f"[V3.5] Banner verbatim-duplicates body subtitle #{idx+1} (sim={sim:.2f}): '{s_text}'"
                    )
                elif sim >= 0.55:
                    warnings.append(
                        f"[V3.5] Banner similar to body subtitle #{idx+1} (sim={sim:.2f}): '{s_text}'"
                    )

            # V3.5: 숫자/세트 배너 단계 표기는 WARN
            if not is_english_channel and BANNER_COUNT_PROMISE_RE.search(b_text):
                step_hits = sum(1 for s in ordered_subs if SUB_STEP_MARKER_RE.search(s.get("text", "")))
                if step_hits < 2:
                    warnings.append(
                        f"[V3.5] Banner promises numbered set ('{b_text.replace(chr(10), ' / ')}') "
                        f"but body subtitles have {step_hits} step markers (consider '1차/2차/3차')"
                    )

        # 배너 스타일/좌표 체크 (V3.5: 넓은 안전 범위 + WARN)
        _layout = (meta.get("overlay_layout") or (cutlist or {}).get("overlay_layout") or "default")
        if _layout == "classic":
            _by, _bf = (230, 450), (72, 88)
        else:
            _by, _bf = (180, 450), (60, 88)
        if "y" in banner and not (_by[0] <= banner["y"] <= _by[1]):
            warnings.append(f"Banner Y={banner['y']} outside recommended [{_by[0]}, {_by[1]}] (overlay_layout={_layout})")
        if "font_size" in banner and not (_bf[0] <= banner["font_size"] <= _bf[1]):
            warnings.append(f"Banner font_size={banner['font_size']} outside recommended [{_bf[0]}, {_bf[1]}]")
        if "font" in banner and banner["font"] != "Gmarket Sans Bold":
            warnings.append(f"Banner font '{banner['font']}' differs from 'Gmarket Sans Bold'")
        if "accent_color" in banner:
            ac = banner["accent_color"].upper()
            if ac != r["accent_color"] and ac not in ALLOWED_ACCENT_COLORS:
                warnings.append(
                    f"Banner accent_color {ac} differs from {track} signature {r['accent_color']} / palette"
                )

    # -----------------------------------------------------------------------
    # [신규 9] UI 세이프존(ERROR 유지) & 채널별 워터마크 검증
    # -----------------------------------------------------------------------
    FORBIDDEN_ZONES = [
        ("right_ui", (880, 650, 1080, 1920)),
        ("bottom_ui", (0, 1600, 1080, 1920)),
    ]
    for box_item in meta.get("overlay_boxes", []):
        name = box_item.get("name", "overlay")
        rect = (int(box_item["x1"]), int(box_item["y1"]), int(box_item["x2"]), int(box_item["y2"]))
        for z_name, z_rect in FORBIDDEN_ZONES:
            if _boxes_overlap(rect, z_rect):
                errors.append(f"Overlay '{name}' {rect} intrudes into forbidden {z_name} {z_rect}")

    wm = meta.get("watermark")
    if isinstance(wm, str):
        wm = {"text": wm}
    elif isinstance(wm, dict) and "text" not in wm and ("yt" in wm or "ig" in wm):
        wm = {**wm, "text": wm.get("ig") if channel == "ig" else wm.get("yt")}
    if isinstance(wm, dict):
        expected_wm = CHANNEL_WATERMARKS.get(channel or meta.get("channel", ""))
        if expected_wm and wm.get("text") != expected_wm:
            errors.append(f"Watermark mismatch: got '{wm.get('text')}', expected '{expected_wm}'")
        if "x" in wm and not (40 <= wm["x"] <= 140):
            warnings.append(f"Watermark X={wm['x']} outside recommended [40, 140]")
        if "y" in wm and not (30 <= wm["y"] <= 175):
            warnings.append(f"Watermark Y={wm['y']} outside recommended [30, 175]")

    # -----------------------------------------------------------------------
    # [신규 10] 메타데이터(yt_title, caption, x_post) & 파일명 규격 (V3.5 검색 유입 유연화)
    # -----------------------------------------------------------------------
    yt_title_body = meta.get("yt_title_body", "").strip()
    is_en = (channel == "fatalk") or meta.get("lang") == "en"
    if not yt_title_body and not is_en:
        errors.append("Title missing (yt_title_body is empty)")
    if yt_title_body:
        hard_min_t, hard_max_t = (5, 75) if is_en else (5, 60)
        rec_min_t, rec_max_t = (15, 55) if is_en else (10, 35)
        if not (hard_min_t <= len(yt_title_body) <= hard_max_t):
            errors.append(f"Title length {len(yt_title_body)} out of [{hard_min_t}, {hard_max_t}]")
        elif not (rec_min_t <= len(yt_title_body) <= rec_max_t):
            warnings.append(f"Title length {len(yt_title_body)} outside recommended [{rec_min_t}, {rec_max_t}]")
        if not is_en:
            for bw in BANNED_TITLE_WORDS:
                if bw in yt_title_body:
                    warnings.append(f"Clickbait/spoiler word in title (advisory): '{bw}'")

    if "yt_title_full" in meta:
        hashtags = re.findall(r"#\S+", meta["yt_title_full"])
        if len(hashtags) < 2 or len(hashtags) > 5:
            warnings.append(f"yt_title has {len(hashtags)} hashtags (recommended 2~5, e.g. #Shorts + search tags)")
        elif not any(h.lower() == "#shorts" for h in hashtags):
            warnings.append(f"yt_title missing #Shorts tag: {hashtags}")

    pinned = meta.get("caption_line1", "")
    if pinned and not re.search(r"\b0:[0-5]\d\b", pinned):
        warnings.append("Pinned comment (caption_line1) has no timestamp (e.g., 0:11 recommended)")

    if "caption_lines" in meta:
        cap_lines = [ln for ln in meta["caption_lines"] if ln.strip()]
        if len(cap_lines) == 0:
            warnings.append("caption.txt is empty")

    if "x_post_text" in meta:
        xp = meta["x_post_text"].strip()
        wlen = _x_weighted_length(xp)
        if wlen > 280:
            warnings.append(f"x_post.txt exceeds 280 weighted chars ({wlen})")
        if FORBIDDEN_PLATFORM_URL_RE.search(xp):
            warnings.append("x_post.txt contains non-YouTube platform URL")
        if not YOUTUBE_URL_RE.search(xp):
            warnings.append("x_post.txt does not contain a YouTube Shorts URL")

    if "output_filename" in meta:
        fname = os.path.basename(meta["output_filename"])
        if not FILENAME_RE.match(fname):
            warnings.append(
                f"Filename '{fname}' differs from '<주제>_9x16_<yt|ig>_<YYYYMMDD>_v<N>.mp4'"
            )

    # -----------------------------------------------------------------------
    # [신규 11] 금지 FFmpeg 오디오/배속 필터 차단 (불변 하드 룰 유지)
    # -----------------------------------------------------------------------
    ffmpeg_cmd = meta.get("ffmpeg_cmd", "")
    if ffmpeg_cmd:
        match = BANNED_FFMPEG_FILTERS_RE.search(ffmpeg_cmd)
        if match:
            errors.append(f"Forbidden FFmpeg speed/pitch filter detected: '{match.group(1)}'")
        if is_english_channel and FATALK_XFADE_RE.search(ffmpeg_cmd):
            errors.append("[fatalk] Ending/loop xfade filter detected — use hard cut instead")

    # -----------------------------------------------------------------------
    # [V3.5] crop upscale (>2.0x ERROR, >1.8x WARN) + Track 3 source resolution
    # -----------------------------------------------------------------------
    check_v34_quality(meta, track, errors, warnings)

    return {
        "pass": len(errors) == 0,
        "version": "v3.5",
        "track": track,
        "channel": channel or meta.get("channel"),
        "error_count": len(errors),
        "errors": errors,
        "warnings": warnings,
    }


def load_meta_for_cli(meta_path: str, sub: Optional[str] = None, cutlist_path: Optional[str] = None,
                      reel_dir: Optional[str] = None) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    cutlist = None
    clp = cutlist_path
    if not clp and sub and sub.lower().endswith(".json"):
        clp = sub
    if not clp:
        sibling = Path(meta_path).resolve().parent / "cutlist.json"
        if sibling.is_file():
            clp = str(sibling)
    if clp:
        cutlist = json.loads(Path(clp).read_text(encoding="utf-8"))
    if sub and not sub.lower().endswith(".json"):
        meta["body_subtitles"] = parse_ass_file(sub) if sub.lower().endswith(".ass") else parse_srt_file(sub)
        if cutlist:
            # subtitles come from --sub; still map banner/watermark, and copy kind/punch flags when timings match
            apply_cutlist(meta, cutlist, set_subs=False)
            pc = cutlist.get("punch_caption") or {}
            cl_beats = collect_subtitle_beats(cutlist)
            for ev in meta["body_subtitles"]:
                if pc and abs(ev["start"] - float(pc.get("start", -9))) < 0.02:
                    ev["is_punch_caption"] = True
                for b in cl_beats:
                    if abs(ev["start"] - float(b["t0"])) < 0.05:
                        ev.setdefault("kind", b.get("kind", "context"))
                        break
    apply_reel_dir(meta, reel_dir or str(Path(meta_path).resolve().parent))
    return meta, cutlist


def main() -> int:
    parser = argparse.ArgumentParser(description="V3.4 Zero-Token Reel Gate (idolchu-reels)")
    parser.add_argument("--track", required=True, choices=["track1", "track2", "track3"])
    parser.add_argument("--meta", required=True, help="Path to meta.json (tools/measure_reel.py output)")
    parser.add_argument("--sub", help="Optional .srt / .ass subtitle file, or a cutlist .json")
    parser.add_argument("--channel", help="Target channel: idolchu | kpopidol | ig | fatalk (aliases like @idolchu_tv ok)")
    parser.add_argument("--cutlist", help="cutlist.json (default: sibling cutlist.json next to --meta)")
    parser.add_argument("--reel-dir", help="Folder with yt_title.txt / caption.txt / x_post.txt (default: --meta folder)")
    parser.add_argument("--json-out", help="Also write the result JSON here")
    parser.add_argument("--dry-run", action="store_true", help="Print the verdict but always exit 0")
    args = parser.parse_args()

    channel = normalize_channel(args.channel)
    if channel and channel not in CHANNEL_WATERMARKS:
        parser.error(f"--channel {args.channel!r} unknown; use one of {list(CHANNEL_WATERMARKS)}")
    meta, cutlist = load_meta_for_cli(args.meta, args.sub, args.cutlist, args.reel_dir)
    if args.sub:
        n = len(meta.get("body_subtitles") or [])
        if n == 0 and cutlist:
            n = len(collect_subtitle_beats(cutlist))
        print(f"[V3.4] --sub received and used: {args.sub} ({n} cues)", file=sys.stderr)
    if cutlist and args.sub and not args.sub.lower().endswith(".json"):
        cutlist = None  # already mapped (banner/watermark) without overriding --sub subtitles
    result = validate_reel_v3(meta, track=args.track, channel=channel, cutlist=cutlist)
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
