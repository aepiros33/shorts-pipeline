#!/usr/bin/env python3
"""원영 QC V3.3 입력 패키지 생성 (0토큰, 로컬 전용).

usage:
  python3 tools/make_qc_package.py reels/<slug> <N> --video <MEDIA>/<name>_9x16_yt_<date>_v<N>.mp4 [--out DIR]

Requires reels/<slug>/reel_gate_v<N>.json with "pass": true (else exit 1: 원영 호출 금지).
Writes to --out (default /workspace/qc_packages/<slug>_v<N>/, outside git because it holds images):
  contact_sheet_1fps.jpg   1초 단위 프레임 (0s,1s,2s,...), 각 칸에 타임스탬프
  stt_whisper.json/.srt    로컬 faster-whisper(small) 실제 음성 STT, 구간+단어 타임스탬프
  subs_v<N>.srt            적용된 자막 (cutlist -> tools/cutlist_to_srt.py, 렌더러와 같은 beat)
  sync_table.md            자막 구간별로 겹치는 STT 대사 나란히 (오디오-자막 싱크 확인용)
  manifest.json            최종 mp4 경로, 위 파일 경로, reel_gate 결과, 채널/트랙
  drive_meta.json          제목·고정댓글 문구 (자동 댓글 API 폐기, Drive 동봉용)
"""
import argparse, json, math, os, shutil, subprocess, sys, tempfile
from datetime import datetime

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)
from cutlist_to_srt import cutlist_to_srt  # noqa: E402
from reel_meta import write_drive_meta  # noqa: E402
from validate_reel_v3 import normalize_channel  # noqa: E402


def ts(t):
    ms = int(round(t * 1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def probe_dur(video):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def contact_sheet(video, dur, out, cols=5, tw=216, th=384):
    from PIL import Image, ImageDraw, ImageFont
    n = int(math.floor(dur)) + 1
    times = [min(float(i), dur - 0.05) for i in range(n)]
    rows = math.ceil(n / cols)
    sheet = Image.new("RGB", (cols * tw, rows * th), "black"); d = ImageDraw.Draw(sheet)
    fnt = None
    for fp in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/malgunbd.ttf",
        os.path.join(os.path.dirname(TOOLS), "karina", "template", "fonts", "GmarketSansBold_full.ttf"),
    ):
        if os.path.isfile(fp):
            try:
                fnt = ImageFont.truetype(fp, 20)
                break
            except OSError:
                pass
    if fnt is None:
        fnt = ImageFont.load_default()
    with tempfile.TemporaryDirectory() as td:
        for i, t in enumerate(times):
            p = os.path.join(td, f"f{i}.png")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", p], check=True)
            with Image.open(p) as _im:
                im = _im.convert("RGB").resize((tw, th))
            x, y = (i % cols) * tw, (i // cols) * th
            sheet.paste(im, (x, y))
            d.rectangle([x, y, x + 74, y + 28], fill="black"); d.text((x + 4, y + 3), f"{t:.0f}s", font=fnt, fill="yellow")
    sheet.save(out, quality=88)
    return n


def whisper_stt(video, model_name="small"):
    from faster_whisper import WhisperModel
    import numpy as np
    # decode with ffmpeg (16 kHz mono f32) instead of PyAV: box PyAV/faster-whisper versions clash
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segs, info = model.transcribe(audio, language="ko", word_timestamps=True, vad_filter=False, beam_size=5)
    out = []
    for s in segs:
        out.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip(),
                    "words": [{"start": round(w.start, 2), "end": round(w.end, 2), "word": w.word.strip()} for w in (s.words or [])]})
    return {"model": f"faster-whisper {model_name} (local, cpu int8)", "language": info.language, "segments": out}


def parse_srt(text):
    items = []
    for block in text.strip().split("\n\n"):
        ls = block.strip().splitlines()
        if len(ls) >= 3 and "-->" in ls[1]:
            a, b = [x.strip() for x in ls[1].split("-->")]
            f = lambda s: (lambda h, m, rest: int(h) * 3600 + int(m) * 60 + float(rest.replace(",", ".")))(*s.split(":"))
            items.append({"start": f(a), "end": f(b), "text": " / ".join(ls[2:])})
    return items


def sync_table(subs, stt):
    words = [w for s in stt["segments"] for w in s["words"]]
    rows = ["| # | 자막 구간 | 화면 자막 | 같은 구간 STT(단어 중심이 구간 안) |", "|---|---|---|---|"]
    for i, s in enumerate(subs, 1):
        heard = " ".join(w["word"] for w in words if s["start"] <= (w["start"] + w["end"]) / 2 < s["end"])
        rows.append(f"| {i} | {s['start']:.2f}–{s['end']:.2f} | {s['text']} | {heard or '(음성 없음/BGM)'} |")
    return "\n".join(rows) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("reel_dir"); ap.add_argument("ver")
    ap.add_argument("--video", required=True, help="final 1080 mp4")
    ap.add_argument("--cutlist", help="default <reel_dir>/cutlist.json")
    ap.add_argument("--gate", help="default <reel_dir>/reel_gate_v<N>.json")
    ap.add_argument("--out", help="default /workspace/qc_packages/<slug>_v<N>")
    ap.add_argument("--model", default="small")
    a = ap.parse_args()
    ver = str(a.ver).lstrip("v")
    rd = os.path.abspath(a.reel_dir); slug = os.path.basename(rd.rstrip("/\\"))
    gate_p = os.path.abspath(a.gate or os.path.join(rd, f"reel_gate_v{ver}.json"))
    if not os.path.isfile(gate_p) or not json.load(open(gate_p, encoding="utf-8")).get("pass"):
        sys.exit(f"QC PACKAGE REFUSED: {gate_p} missing or not PASS -> 원영 호출 금지, 카리나 자체 수정 후 재렌더")
    gate = json.load(open(gate_p, encoding="utf-8"))
    video = os.path.abspath(a.video)
    if not os.path.isfile(video):
        sys.exit(f"video not found: {video}")
    default_qc_root = os.path.join(os.path.dirname(os.path.dirname(TOOLS)), "qc_packages")
    out = os.path.abspath(a.out or os.path.join(default_qc_root, f"{slug}_v{ver}"))
    os.makedirs(out, exist_ok=True)
    cl_p = os.path.abspath(a.cutlist or os.path.join(rd, "cutlist.json"))
    cl = json.load(open(cl_p, encoding="utf-8"))

    srt_p = os.path.join(out, f"subs_v{ver}.srt")
    open(srt_p, "w", encoding="utf-8").write(cutlist_to_srt(cl))
    dur = probe_dur(video)
    cs_p = os.path.join(out, "contact_sheet_1fps.jpg")
    n_frames = contact_sheet(video, dur, cs_p)
    stt = whisper_stt(video, a.model)
    stt_json = os.path.join(out, "stt_whisper.json"); stt_srt = os.path.join(out, "stt_whisper.srt")
    json.dump(stt, open(stt_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    open(stt_srt, "w", encoding="utf-8").write("\n".join(
        f"{i}\n{ts(s['start'])} --> {ts(s['end'])}\n{s['text']}\n" for i, s in enumerate(stt["segments"], 1)))
    sync_p = os.path.join(out, "sync_table.md")
    open(sync_p, "w", encoding="utf-8").write(f"# {slug} v{ver} 자막 vs Whisper STT\n\n" + sync_table(parse_srt(open(srt_p, encoding='utf-8').read()), stt))
    shutil.copy(gate_p, os.path.join(out, os.path.basename(gate_p)))
    for f in ("yt_title.txt", "comment.txt", "caption.txt", "meta.json"):
        if os.path.isfile(os.path.join(rd, f)):
            shutil.copy(os.path.join(rd, f), os.path.join(out, f))
    # Pinned comment goes to Drive as meta; auto comment API is retired.
    meta_paths = write_drive_meta(rd, dests=[out])
    manifest = {
        "slug": slug, "version": int(ver) if ver.isdigit() else ver,
        "created_kst": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "channel": normalize_channel(gate.get("channel") or cl.get("watermark") or "idolchu"),
        "track": gate.get("track") or cl.get("track"),
        "headline": cl.get("headline"),
        "final_mp4": video, "duration_sec": round(dur, 2),
        "contact_sheet_1fps": cs_p, "contact_sheet_frames": n_frames,
        "stt_whisper_json": stt_json, "stt_whisper_srt": stt_srt,
        "applied_subtitles_srt": srt_p, "sync_table": sync_p,
        "reel_gate": {"file": gate_p, "pass": gate.get("pass"), "warnings": gate.get("warnings", [])},
        "qc_spec": "rules/roles_v3_1/WONYOUNG_QC.md (V3.3)",
        "drive_meta": meta_paths,
        "auto_comment_api": "disabled",
    }
    mp = os.path.join(out, "manifest.json")
    json.dump(manifest, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    print(f"QC PACKAGE READY -> {out}")


if __name__ == "__main__":
    main()
