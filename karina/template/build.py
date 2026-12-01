#!/usr/bin/env python3
"""Generic reel renderer. Everything comes from cutlist.json — never write a per-reel build.py.
usage: python3 build.py CUTLIST.json --media MEDIA_DIR (--preview540 | --final1080) [--ver N]
  MEDIA_DIR holds src/ (cut clips, cut['local']) and the main-audio file (main_audio.file, default proxy/<src>.mp4).
  Writes MEDIA_DIR/work/{seg,txt}, work/layout.json (for tools/sub_face_check.py), shots_final.json and
  <name>_9x16_yt_<date>_v<ver>[_preview540].mp4 (name/date from cutlist 'name'/'date' or slug 'YYYYMMDD_name').
Fields used (see cutlist_sample.json): headline[2], headline_until, cuts[].{n,out,local,local_ss,crop,zoom?,speed?,sub,credit},
  main_audio.{src,start,end,file?,tail?{start,end,file?}}, loop (default true: last cut dissolves 0.8s into c1's first frame),
  watermark (default env REEL_WM or @idolchu_tv), subtitle_style ('blackbox' default | 'stroke').
  overlay_layout (optional, default 'default'): reusable banner/watermark preset. 'face_safe' raises the 2-line banner into the top 8–10% margin, shrinks type 15%, and parks the watermark in the top-left margin so tight CUs do not cover the face. See karina/template/overlay_layouts.py. Existing reels are unchanged.
  Optional (v8, backward compatible): main_audio.premix (path under MEDIA_DIR to a ready-made mix wav; loudnorm/limiter still applied),
  headline_hl_color (V3 track colour for the one highlighted headline word, e.g. '#FFD700'),
  cuts[].sub2 + cuts[].sub2_at (second subtitle shown from sub2_at seconds into the cut), cuts[].subs (optional list of {at, lines, kind?, speaker?}; overrides sub/sub2, any number of beats; speaker draws an orange tag on dialogue bubbles), bottom_vignette (true: soft dark gradient y>=1560).
  --check-subs: validate subtitle display durations (>=1.5s, final punchline exempt / warn if >1.0s) and exit without rendering.
  0-token gates (2026-11-24): --final1080 refuses to render unless reels/<slug>/sourcing_gate.json is a PASS from
  tools/reel_gate.py sourcing (reels dated before 20261125 only warn), and after rendering it runs
  tools/reel_gate.py reel (validate_reel_v3.py --track --meta --sub --channel). FAIL exits 2: do not hand to 원영.
  On gate PASS it runs tools/make_qc_package.py (원영 V3.3 package -> /workspace/qc_packages/<slug>_v<N>/); failure exits 3.
  V3.2/V3.3: refuses a cut whose source id equals candidate.json reference_short_url; if reference_text exists, flags banner/sub copy.  V3.4: crop upscale >1.8x fails; letterbox 4:5/16:9 + dark blur fill; scale flags=lanczos + unsharp; final -crf 17 -pix_fmt yuv420p; 1080x1920@30 default (2160x3840 only for 4K vertical fancam, 60fps only for 60fps fancam); Track 3 12–18 Mbps / 20–45MB per ~19s; meta.json records video_bitrate_mbps, file_size_mb, min_crop_width_px, max_zoom_factor."""
import subprocess, json, sys, os, argparse
from PIL import Image, ImageDraw, ImageFont, ImageFilter
TPL = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(TPL, '..', '..', 'tools')))
sys.path.insert(0, TPL)
from overlay_layouts import resolve_overlay
from validate_reel_v3 import (
    check_subtitle_display, report_subtitle_display, normalize_channel,
    CHANNEL_DURATION_ENFORCED, TRACK_RULES,
)
from validate_sourcing import check_cutlist_against_reference, load_sidecar_candidate
from crop_quality import (
    CropQualityError, assert_cuts_ok, letterbox_dest, normalize_letterbox, probe_video_size,
)
from output_quality import (
    choose_output, ensure_delivery, final_codec_args, merge_quality_into_meta,
    probe_sources_for_cuts, quality_fields, scale_vf as _oq_scale_vf,
)
ap = argparse.ArgumentParser(); ap.add_argument('cutlist'); ap.add_argument('--media', help='required unless --check-subs'); ap.add_argument('--ver', default='1'); ap.add_argument('--out', help='output file name (default <name>_9x16_yt_<date>_v<ver>[_preview540].mp4)')
ap.add_argument('--check-subs', action='store_true', help='subtitle min-display check only; no render, no media writes')
ap.add_argument('--channel', help='reel gate channel (idolchu|kpopidol|ig|fatalk; default from cutlist channel/watermark)')
g = ap.add_mutually_exclusive_group(); g.add_argument('--preview540', action='store_true'); g.add_argument('--final1080', action='store_true')
A = ap.parse_args()
if not A.check_subs:
    if not A.media: ap.error('--media is required unless --check-subs')
    if not (A.preview540 or A.final1080): ap.error('one of --preview540 / --final1080 is required unless --check-subs')
CLP = os.path.abspath(A.cutlist); CL = json.load(open(CLP, encoding='utf-8')); OV = resolve_overlay(CL)
_sub = check_subtitle_display(CL)
report_subtitle_display(_sub)
if not _sub['pass']:
    sys.exit(1)
# pre-render length check (V3.5: per-track flexible range, or channel enforced range if configured)
_ch = normalize_channel(A.channel or CL.get('channel') or CL.get('watermark') or 'idolchu')
_tr = (CL.get('track') or '').lower()
_tot = round(round(CL['cuts'][-1]['out'][1] * 30) / 30 - round(CL['cuts'][0]['out'][0] * 30) / 30, 3)
if _ch in CHANNEL_DURATION_ENFORCED:
    _lo, _hi = CHANNEL_DURATION_ENFORCED[_ch]
    if not (_lo <= _tot <= _hi):
        sys.exit(f"LENGTH FAIL: cutlist {_tot:.2f}s out of channel '{_ch}' range [{_lo}, {_hi}] — 렌더 안 함, 컷 조정 후 다시")
    print(f"length OK: {_tot:.2f}s in [{_lo}, {_hi}] ({_ch})")
elif _tr in TRACK_RULES:
    _lo, _hi = TRACK_RULES[_tr]['min_dur'], TRACK_RULES[_tr]['max_dur']
    if not (_lo <= _tot <= _hi):
        sys.exit(f"LENGTH FAIL: cutlist {_tot:.2f}s out of {_tr} range [{_lo}, {_hi}] — 렌더 안 함, 컷 조정 후 다시")
    print(f"length OK: {_tot:.2f}s in [{_lo}, {_hi}] ({_tr})")
GATE_CUTOFF_DATE = '20261125'  # sourcing gate is mandatory for reels dated from this day
REEL_DIR = os.path.dirname(CLP); REPO = os.path.abspath(os.path.join(TPL, '..', '..'))
_ref = check_cutlist_against_reference(CL, load_sidecar_candidate(REEL_DIR))
if _ref['errors']:
    sys.exit('REFERENCE SOURCE FAIL:\n  ' + '\n  '.join(_ref['errors']))
if A.check_subs:
    sys.exit(0)
if A.final1080:
    _sg = os.path.join(REEL_DIR, 'sourcing_gate.json')
    _sg_ok = os.path.isfile(_sg) and json.load(open(_sg, encoding='utf-8')).get('pass') is True
    _date = str(CL.get('date') or CL.get('slug', '').split('_')[0])
    if not _sg_ok:
        if _date >= GATE_CUTOFF_DATE:
            sys.exit(f'SOURCING GATE missing/FAIL: {_sg}\n  run: python3 tools/reel_gate.py sourcing --candidate {REEL_DIR}/candidate.json --channel <ch> --slot "YYYY-MM-DD HH:MM"\n  (유진 소재가 validate_sourcing.py를 통과해야 제작 진행)')
        print(f'WARN legacy reel {_date}: no sourcing_gate.json PASS (mandatory from {GATE_CUTOFF_DATE})', file=sys.stderr)
os.chdir(A.media)
PREVIEW = A.preview540
slug = CL.get('slug', 'reel'); DATE = CL.get('date') or slug.split('_')[0]; NAME = CL.get('name') or slug.split('_', 1)[-1]
FONT = os.environ.get('REEL_FONT') or os.path.join(TPL, 'fonts', 'GmarketSansBold_full.ttf')
CUTS = CL['cuts']
_src_infos = probe_sources_for_cuts(CUTS, [os.getcwd(), REEL_DIR])
OUTW, OUTH, FPS, _out_why = choose_output(_src_infos, preview=PREVIEW)
W, H = 1080, 1920  # text / layout canvas stays 1080x1920 and is scaled to the output
SEG_W, SEG_H = (W, H) if PREVIEW else (OUTW, OUTH)
print(f"output {OUTW}x{OUTH} @{FPS}fps ({_out_why})")
YEL = (255, 229, 0); WHITE = (255, 255, 255); BLACK = (0, 0, 0)
HL_SIZE, HL_STROKE, HL_LH = 80, 8, 1.18; SUB_SIZE, SUB_STROKE = 64, 6; SUB_CY, SUB_CX = 1390, 540   # checklist §2/§5; subtitles truly centred (x=540)
FR = [round(CUTS[0]['out'][0] * FPS)] + [round(c['out'][1] * FPS) for c in CUTS]; T = [f / FPS for f in FR]
for i, c in enumerate(CUTS): c['dur'] = T[i + 1] - T[i]; c['frames'] = FR[i + 1] - FR[i]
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
SUB_STYLE = CL.get('subtitle_style', 'blackbox')   # 'blackbox' (standard since 2026-11-18) | 'stroke' (old outline style)
HL_UNTIL = CL.get('headline_until', 99.0); LOOP = 0.8 if CL.get('loop', False) else 0.0; TAILXF = 0.30
MA = CL['main_audio']; MAFILE = MA.get('file') or f"proxy/{MA['src']}.mp4"
AF = "loudnorm=I=-14:TP=-1.5:LRA=11"
WM = CL.get('watermark') or os.environ.get('REEL_WM') or '@idolchu_tv'
# V3.5: single-pass crf 17 (preview 23). Resize uses lanczos + single mild unsharp in seg() only (never re-sharpen text/render).
FINAL_CRF = 17
UNSHARP = "unsharp=5:5:0.7:5:5:0.0"
def scale_vf(w, h, sharpen=True):
    return _oq_scale_vf(w, h, sharpen=sharpen)
CODEC = final_codec_args(PREVIEW, OUTW, OUTH, CL.get('track'))
def run(cmd):
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode: print(' '.join(map(str, cmd))[:1500]); print(r.stderr[-2000:]); sys.exit(1)
    return r
def font(sz): return ImageFont.truetype(FONT, sz)
def parse(line):   # "[yellow] white" -> [(text, highlighted)]
    segs, cur, hl = [], '', False
    for ch in line:
        if ch == '[': segs.append((cur, False)); cur = ''; hl = True
        elif ch == ']': segs.append((cur, True)); cur = ''; hl = False
        else: cur += ch
    segs.append((cur, hl)); return [s for s in segs if s[0]]
BOXES = {}
BOX_PAD, BOX_R, BOX_A = 20, 18, 190   # blackbox: padding px, corner radius, alpha (190 ≈ 75%)
def text_png(path, lines, size, stroke, cx, cy, line_h, key, alpha=255, shadow=False, box=False, box_fill=None, box_outline=None, fg_color=None, hl_color=None, box_r=BOX_R):
    f = font(size); txt = Image.new('RGBA', (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(txt)
    if box: stroke = 0; line_h = max(line_h, size + 2 * BOX_PAD + 6)
    y0 = cy - line_h * len(lines) / 2
    fg = fg_color or WHITE; hlc = hl_color or YEL; bf = box_fill or (0, 0, 0, BOX_A)
    for i, line in enumerate(lines):
        segs = parse(line); tw = d.textlength(''.join(s for s, _ in segs), font=f); x = cx - tw / 2; y = y0 + i * line_h + line_h / 2
        if box:   # ink-centred rounded box behind this line
            l, t, r, b = d.textbbox((x, y), ''.join(s for s, _ in segs), font=f, anchor='lm')
            d.rounded_rectangle((l - BOX_PAD, t - BOX_PAD * 0.75, r + BOX_PAD, b + BOX_PAD * 0.75), radius=box_r, fill=bf, outline=box_outline, width=3 if box_outline else 0)
        for s, hl in segs:
            d.text((x, y), s, font=f, fill=(hlc if hl else fg) + (alpha,), stroke_width=stroke, stroke_fill=BLACK + (alpha,), anchor='lm'); x += d.textlength(s, font=f)
    bb = txt.getbbox()
    if shadow:
        a = txt.split()[3].point(lambda v: v * 0.5); sh = Image.new('RGBA', (W, H), (0, 0, 0, 0)); sh.putalpha(a); sh = sh.filter(ImageFilter.GaussianBlur(3))
        sh2 = Image.new('RGBA', (W, H), (0, 0, 0, 0)); sh2.paste(sh, (5, 5)); txt = Image.alpha_composite(sh2, txt)
    txt.save(path); BOXES[key] = dict(bbox=bb)
def add_speaker_tag(path, speaker, key):
    """Small orange speaker tag pinned to the top-left of a dialogue bubble (cuts[].subs[].speaker, 2026-11-22)."""
    im = Image.open(path); bb = im.getbbox()
    if not bb or not speaker: return
    d = ImageDraw.Draw(im); f = font(34); tw = d.textlength(speaker, font=f)
    x0, y1 = bb[0] + 6, bb[1] - 4; y0 = y1 - 50
    d.rounded_rectangle((x0, y0, x0 + tw + 32, y1), radius=16, fill=(255, 150, 30, 245))
    d.text((x0 + 16, (y0 + y1) / 2), speaker, font=f, fill=(255, 255, 255, 255), anchor='lm')
    im.save(path); BOXES[key] = dict(bbox=im.getbbox())
def blank(path, key): Image.new('RGBA', (W, H), (0, 0, 0, 0)).save(path); BOXES[key] = dict(bbox=None)
def sub_style_kw(ev):
    if CL.get('distinct_sub_styles') and ev.get('kind') == 'dialogue':
        return dict(size=56, cy=CL.get('dialogue_cy', 1320), line_h=84, box=True, box_fill=(255, 248, 224, 242), box_outline=(255, 195, 65, 255), fg_color=(24, 24, 28), hl_color=(210, 42, 42), box_r=24)
    cy = 1415 if CL.get('distinct_sub_styles') else SUB_CY
    sz = CL.get('context_size', SUB_SIZE)
    return dict(size=sz, cy=cy, line_h=84, box=(SUB_STYLE == 'blackbox'))
def make_texts():
    hlsz = int(OV['headline_size'])
    hl_stroke = int(OV['headline_stroke'])
    hl_cy = int(OV['headline_cy'])
    hl_lh = round(hlsz * float(OV['headline_lh']))
    text_png('work/txt/headline.png', CL['headline'], hlsz, hl_stroke, 540, hl_cy, hl_lh, 'headline', shadow=True, hl_color=(tuple(int(CL['headline_hl_color'].lstrip('#')[i:i+2], 16) for i in (0, 2, 4)) if CL.get('headline_hl_color') else None))   # V3: track signature colour (track1 #FFD700 / track2 #FFE500 / track3 #FF3B30)
    for c in CUTS:
        evs = iter_sub_events(c)
        if evs:
            kw0 = sub_style_kw(evs[0])
            text_png(f"work/txt/sub_{c['n']}.png", evs[0]['lines'], kw0.pop('size'), SUB_STROKE, SUB_CX, kw0.pop('cy'), kw0.pop('line_h'), 'sub_' + c['n'], **kw0)
            if evs[0]['kind'] == 'dialogue' and evs[0].get('speaker') and CL.get('distinct_sub_styles'): add_speaker_tag(f"work/txt/sub_{c['n']}.png", evs[0]['speaker'], 'sub_' + c['n'])
            for i, ev in enumerate(evs[1:], start=2):
                kwi = sub_style_kw(ev)
                text_png(f"work/txt/sub{i}_{c['n']}.png", ev['lines'], kwi.pop('size'), SUB_STROKE, SUB_CX, kwi.pop('cy'), kwi.pop('line_h'), f"sub{i}_" + c['n'], **kwi)
                if ev['kind'] == 'dialogue' and ev.get('speaker') and CL.get('distinct_sub_styles'): add_speaker_tag(f"work/txt/sub{i}_{c['n']}.png", ev['speaker'], f"sub{i}_" + c['n'])
        else:
            blank(f"work/txt/sub_{c['n']}.png", 'sub_' + c['n'])
        if c.get('credit'):
            _ccy = int(c.get('credit_cy') or CL.get('credit_cy') or 1548)  # default 1548; this reel uses 1580 to sit below mid-frame, above Shorts UI (Y<1600)
            text_png(f"work/txt/cr_{c['n']}.png", [c['credit']], 26, 3, SUB_CX, _ccy, 34, 'cr_' + c['n'], alpha=230)
        else: blank(f"work/txt/cr_{c['n']}.png", 'cr_' + c['n'])
    im = Image.new('RGBA', (W, H), (0, 0, 0, 0)); ImageDraw.Draw(im).text((int(OV['wm_x']), int(OV['wm_y'])), WM, font=font(int(OV['wm_size'])), fill=tuple(OV['wm_fill']), anchor='lm')
    im.save('work/txt/wm.png')
    im = Image.new('RGBA', (W, H), (0, 0, 0, 0)); px = im.load()   # top vignette behind the headline
    _vh = int(OV['vignette_h'])
    for y in range(_vh):
        a = int(255 * 0.80 * (1 - y / _vh) ** 1.6)
        for x in range(W): px[x, y] = (0, 0, 0, a)
    if CL.get('bottom_vignette'):   # soft bottom gradient (hides source burned-in captions / platform UI zone), y>=1560
        for y in range(1560, H):
            a = int(255 * 0.85 * min(1, (y - 1560) / 200) ** 1.3)
            for x in range(W): px[x, y] = (0, 0, 0, a)
    im.save('work/txt/vignette.png')
def apply_letterbox(c):
    """Far full shots: center a 4:5 or 16:9 frame on a darkened blurred copy of the same frame."""
    kind = normalize_letterbox(c.get('letterbox') or c.get('fit'))
    if not kind:
        return
    dx, dy, dw, dh = letterbox_dest(kind, SEG_W, SEG_H)
    if not c.get('dest'):
        c['dest'] = [dx, dy, dw, dh]
    c.setdefault('dest_bg', 'dark_blur')
    crop = c.get('crop')
    dummy = crop and len(crop) >= 4 and int(crop[0]) == 0 and int(crop[1]) == 0 and (
        (int(crop[2]) == 1080 and int(crop[3]) == 1920) or (int(crop[2]) == SEG_W and int(crop[3]) == SEG_H)
    )
    if crop and not dummy:
        return
    src = c.get('local')
    size = probe_video_size(src)
    if not size:
        sys.exit(f"LETTERBOX FAIL: cannot probe {src} for cut {c.get('n')} — point local at the original (not a pre-cropped 9:16 clip)")
    sw, sh = size
    aw, ah = (4, 5) if kind == '4:5' else (16, 9)
    if sw / sh >= aw / ah:
        cw = int(round(sh * aw / ah)); ch = sh
    else:
        cw = sw; ch = int(round(sw * ah / aw))
    c['crop'] = [(sw - cw) // 2, (sh - ch) // 2, cw, ch]

def seg(c):
    apply_letterbox(c)
    n = c['frames']; out = f"work/seg/{c['n']}.mp4"; x, y, w, h = c['crop']; sp = c.get('speed', 1.0)   # speed<1 = slow-mo, B-roll only
    dest = c.get('dest')
    if dest:
        dx, dy, dw, dh = dest
        bgf = (f"[b0]scale={SEG_W}:{SEG_H}:force_original_aspect_ratio=increase:flags=lanczos,crop={SEG_W}:{SEG_H},gblur=sigma=36,colorchannelmixer=rr=0.52:gg=0.52:bb=0.52,eq=saturation=1.15[bg];"
               if c.get('dest_bg') == 'dark_blur' else
               f"[b0]scale={SEG_W}:{SEG_H}:force_original_aspect_ratio=increase:flags=lanczos,crop={SEG_W}:{SEG_H},boxblur=24:4,eq=brightness=-0.24:saturation=0.85[bg];")
        fc = (f"[0:v]setpts=(PTS-STARTPTS)/{sp},fps={FPS},split=2[b0][f0];"
              + bgf +
              f"[f0]crop={w}:{h}:{x}:{y},{scale_vf(dw, dh)},setsar=1[fg];"
              f"[bg][fg]overlay={dx}:{dy},setsar=1,setpts=N/{FPS}/TB[v]")
    else:
        if c.get('zoom'):   # creep zoom z0->z1, top-anchored (sharpen only ONCE after zoompan)
            z0, z1 = c['zoom']
            base = (f"setpts=(PTS-STARTPTS)/{sp},fps={FPS},crop={w}:{h}:{x}:{y},"
                    f"scale={2*SEG_W}:{2*SEG_H}:flags=lanczos,"
                    f"zoompan=z='{z0}+({z1}-{z0})*on/{max(n-1, 1)}':x='iw/2-(iw/zoom/2)':y='0':d=1:s={SEG_W}x{SEG_H}:fps={FPS},"
                    f"{UNSHARP},setsar=1" + (',' + c['post_vf'] if c.get('post_vf') else ''))
        else:
            base = f"setpts=(PTS-STARTPTS)/{sp},fps={FPS},crop={w}:{h}:{x}:{y},{scale_vf(SEG_W, SEG_H)},setsar=1" + (',' + c['post_vf'] if c.get('post_vf') else '')   # post_vf: optional per-cut filter
        fc = f'[0:v]{base},setpts=N/{FPS}/TB[v]'
    run(['ffmpeg', '-v', 'error', '-y', '-ss', f"{c['local_ss']:.3f}", '-i', c['local'], '-t', f"{c['dur'] * sp + 1.0:.3f}", '-filter_complex', fc,
         '-map', '[v]', '-frames:v', n, '-an', '-r', FPS, '-c:v', 'libx264', '-crf', 14, '-preset', 'veryfast', '-pix_fmt', 'yuv420p', out])
def loop_video():
    last = CUTS[-1]; src = f"work/seg/{last['n']}.mp4"
    if not LOOP: return src
    run(['ffmpeg', '-v', 'error', '-y', '-i', f"work/seg/{CUTS[0]['n']}.mp4", '-frames:v', 1, 'work/seg/first_f0.png']); s = last['dur'] - LOOP
    run(['ffmpeg', '-v', 'error', '-y', '-i', src, '-loop', 1, '-framerate', FPS, '-t', last['dur'], '-i', 'work/seg/first_f0.png',
         '-filter_complex', f"[1:v]format=yuv420p,setsar=1,fps={FPS},settb=1/{FPS}[f];[0:v]fps={FPS},settb=1/{FPS}[m];[m][f]xfade=transition=fade:duration={LOOP}:offset={s:.4f},format=yuv420p[v]",
         '-map', '[v]', '-frames:v', last['frames'], '-r', FPS, '-c:v', 'libx264', '-crf', 14, '-preset', 'veryfast', 'work/seg/last_loop.mp4'])
    return 'work/seg/last_loop.mp4'
def cut_audio(f, ss, d, o): run(['ffmpeg', '-v', 'error', '-y', '-ss', f'{max(ss, 0):.4f}', '-t', f'{d:.4f}', '-i', f, '-vn', '-af', 'aresample=48000,aformat=channel_layouts=stereo', '-ac', 2, o])
def render_audio():
    total = T[-1]
    end_fade = 0.0 if LOOP else float(CL.get('ending_audio_fade', 0.20))
    end_fade_f = f",afade=t=out:st={max(0.0, total - end_fade):.4f}:d={end_fade:.4f}" if end_fade > 0 else ""
    if MA.get('premix'):   # ready-made mix (voices + ducked BGM, loop seam included): only final loudness/limiter here
        fc = f"[0:a]{AF},alimiter=limit=0.80:level=0,aresample=48000,apad=whole_dur={total:.4f},atrim=0:{total:.4f}{end_fade_f}[aout]"
        run(['ffmpeg', '-v', 'error', '-y', '-i', MA['premix'], '-filter_complex', fc, '-map', '[aout]', '-c:a', 'pcm_s16le', 'work/mix.wav']); return
    mlen = MA['end'] - MA['start']; tl = MA.get('tail'); ls = total - LOOP
    if tl and mlen < total - 0.05:   # main + tail (e.g. post-song cheers) with 0.3s crossfade
        cut_audio(MAFILE, MA['start'], mlen + TAILXF / 2, 'work/seg/a_main.wav')
        cut_audio(tl.get('file') or MAFILE, tl['start'] - TAILXF / 2, total - mlen + TAILXF / 2, 'work/seg/a_tail.wav')
        chain = f"[0:a][1:a]acrossfade=d={TAILXF}:c1=tri:c2=tri[x];"; ins = ['-i', 'work/seg/a_main.wav', '-i', 'work/seg/a_tail.wav']; k = 2
    else:
        cut_audio(MAFILE, MA['start'], total, 'work/seg/a_main.wav'); chain = "[0:a]anull[x];"; ins = ['-i', 'work/seg/a_main.wav']; k = 1
    if LOOP:   # fade out the end, fade in the audio just before c1 so the loop seam is smooth
        cut_audio(MAFILE, MA['start'] - LOOP, LOOP, 'work/seg/a_loopin.wav'); ins += ['-i', 'work/seg/a_loopin.wav']; ms = int(round(ls * 1000))
        chain += f"[x]afade=t=out:st={ls:.4f}:d={LOOP}[m];[{k}:a]afade=t=in:d={LOOP},adelay={ms}|{ms}[l];[m][l]amix=inputs=2:normalize=0:duration=first[mm];"
    else: chain += "[x]anull[mm];"
    fc = chain + f"[mm]{AF},alimiter=limit=0.80:level=0,aresample=48000,apad=whole_dur={total:.4f},atrim=0:{total:.4f}{end_fade_f}[aout]"
    run(['ffmpeg', '-v', 'error', '-y', *ins, '-filter_complex', fc, '-map', '[aout]', '-c:a', 'pcm_s16le', 'work/mix.wav'])
def render(last_vid):
    total = T[-1]; vids = [f"work/seg/{c['n']}.mp4" for c in CUTS[:-1]] + [last_vid]; inp = []
    for v in vids: inp += ['-i', v]
    ovl = ['work/txt/vignette.png', 'work/txt/headline.png'] + [f"work/txt/sub_{c['n']}.png" for c in CUTS] + [f"work/txt/cr_{c['n']}.png" for c in CUTS] + ['work/txt/wm.png', f"work/txt/sub_{CUTS[0]['n']}.png", 'work/txt/headline.png']
    EX = []  # extra subtitle beats (sub2+, or subs[1:])
    for j, c in enumerate(CUTS):
        evs = iter_sub_events(c)
        for i, ev in enumerate(evs[1:], start=2):
            EX.append((j, i, ev, f"work/txt/sub{i}_{c['n']}.png"))
    ovl += [path for *_, path in EX]
    for o in ovl: inp += ['-loop', 1, '-framerate', FPS, '-t', f'{total + 1:.3f}', '-i', o]
    nv = len(vids); oi = nv + 1; N = len(CUTS)
    _ov_scale = f'scale={SEG_W}:{SEG_H}:flags=lanczos,' if (SEG_W, SEG_H) != (W, H) else ''
    _vignette = f'[{nv}:v]{_ov_scale}format=rgba[vg0];[base][vg0]overlay=0:0[vg];' if _ov_scale else f'[base][{nv}:v]overlay=0:0[vg];'
    st = dict(cur='vg', k=0, fc=''.join(f'[{i}:v]' for i in range(nv)) + f'concat=n={nv}:v=1:a=0,setpts=N/{FPS}/TB,format=yuv420p[base];' + _vignette)
    def ov(idx, enable, extra=''):
        src = f'[{idx}:v]'
        chain = _ov_scale + (extra or '')
        if chain:
            st['fc'] += f"{src}{chain}[e{st['k']}];"; src = f"[e{st['k']}]"
        st['fc'] += f"[{st['cur']}]{src}overlay=0:0:enable='{enable}'[o{st['k']}];"; st['cur'] = f"o{st['k']}"; st['k'] += 1
    ls = total - LOOP; eps = 0.5 / FPS
    if HL_UNTIL >= total: ov(oi, 'gte(t,0)')   # headline_until >= length: banner stays to the very end (no fade)
    else: ov(oi, f'lt(t,{HL_UNTIL + 0.15:.4f})', f'format=rgba,fade=t=out:st={HL_UNTIL - 0.15:.4f}:d=0.3:alpha=1')
    for j in range(N):
        a, b = T[j], T[j + 1]; c = CUTS[j]; evs = iter_sub_events(c)
        t0_first = a + (evs[0]['at'] if evs else 0.0)
        t1_first = (a + evs[1]['at']) if len(evs) > 1 else None
        mid = t1_first  # first sub ends when the next beat starts (or end of cut)
        if evs and evs[0].get('end') is not None: mid = min(mid if mid else b, a + evs[0]['end'])   # optional 'end' (sec from cut start): subtitle leaves before the cut (e.g. line finished, silent tail to hard cut)
        cr0 = a + float(c.get('credit_at', 0.0))  # source credit can be delayed (e.g. past the 1.5s text-diet window)
        if j == N - 1 and LOOP:
            ov(oi + 1 + j, f'between(t,{t0_first - eps:.4f},{(mid if mid else total) - eps:.4f})', None if mid else f'format=rgba,fade=t=out:st={ls:.4f}:d={LOOP}:alpha=1'); ov(oi + 1 + N + j, f'between(t,{cr0 - eps:.4f},{ls - eps:.4f})')
        else:
            ov(oi + 1 + j, f'between(t,{t0_first - eps:.4f},{(mid if mid else b) - eps:.4f})'); ov(oi + 1 + N + j, f'between(t,{cr0 - eps:.4f},{b - eps:.4f})')
    ov(oi + 1 + 2 * N, 'gte(t,0)')
    if LOOP:   # c1 subtitle + headline fade back in during the dissolve
        ov(oi + 2 + 2 * N, f'gte(t,{ls - eps:.4f})', f'format=rgba,fade=t=in:st={ls:.4f}:d={LOOP}:alpha=1')
        if HL_UNTIL < total: ov(oi + 3 + 2 * N, f'gte(t,{ls - eps:.4f})', f'format=rgba,fade=t=in:st={ls:.4f}:d={LOOP}:alpha=1')   # headline already on screen to the end otherwise
    for q, (j, i, ev, path) in enumerate(EX):   # extra subtitle beats of a cut
        a, b = T[j], T[j + 1]; evs = iter_sub_events(CUTS[j]); k = i - 1  # evs index
        t0 = a + ev['at']; t1 = (a + evs[k + 1]['at']) if k + 1 < len(evs) else b
        if ev.get('end') is not None: t1 = min(t1, a + ev['end'])
        idx = oi + 4 + 2 * N + q
        if j == N - 1 and LOOP and k + 1 >= len(evs):
            ov(idx, f'between(t,{t0 - eps:.4f},{total})', f'format=rgba,fade=t=out:st={ls:.4f}:d={LOOP}:alpha=1')
        else:
            ov(idx, f'between(t,{t0 - eps:.4f},{t1 - eps:.4f})')
    _final_scale = f",{scale_vf(OUTW, OUTH, sharpen=False)}" if (SEG_W, SEG_H) != (OUTW, OUTH) else ""
    fc = st['fc'] + f"[{st['cur']}]tpad=stop=2:stop_mode=clone{_final_scale},setsar=1,fps={FPS}[vout]"
    inp += ['-i', 'work/mix.wav']
    out = A.out or f"{NAME}_9x16_yt_{DATE}_v{A.ver}{'_preview540' if PREVIEW else ''}.mp4"
    run(['ffmpeg', '-v', 'error', '-y', *inp, '-filter_complex', fc, '-map', '[vout]', '-map', f'{nv + len(ovl)}:a', '-frames:v', FR[-1], '-r', FPS, *CODEC, '-ar', 48000, out])
    return out
def layouts():   # 1080x1920 text boxes per frame range for tools/sub_face_check.py
    lay = []; hb = BOXES['headline']['bbox']; hf = round(HL_UNTIL * FPS)
    for j, c in enumerate(CUTS):
        f0, f1 = FR[j], FR[j + 1]; evs = iter_sub_events(c)
        cr = BOXES['cr_' + c['n']]['bbox']
        def boxes_at(t0, t1):
            # pick the sub event active in [t0,t1)
            ev_i = 0
            for k, ev in enumerate(evs):
                if T[j] + ev['at'] <= t0 + 1e-6:
                    ev_i = k
            key = 'sub_' + c['n'] if ev_i == 0 else f"sub{ev_i+1}_" + c['n']
            bb = BOXES.get(key, {}).get('bbox') if evs else None
            return [b for b in (bb, cr) if b]
        # split at headline end and at each sub beat
        marks = {f0, f1}
        if f0 < hf < f1: marks.add(hf)
        for ev in evs[1:]:
            fm = round((T[j] + ev['at']) * FPS)
            if f0 < fm < f1: marks.add(fm)
        pts = sorted(marks)
        for a, b in zip(pts, pts[1:]):
            bx = boxes_at(a / FPS, b / FPS)
            lay.append(dict(f0=a, f1=b, boxes=bx + ([hb] if b <= hf else []), cut=c['n']))
    json.dump(lay, open('work/layout.json', 'w', encoding='utf-8'), indent=1)
    json.dump(dict(events=[dict(cut=c['n'], t0=T[j], t1=T[j + 1]) for j, c in enumerate(CUTS)]), open('shots_final.json', 'w', encoding='utf-8'), indent=1)
if __name__ == '__main__':
    for _d in ('work/txt', 'work/seg'): os.makedirs(_d, exist_ok=True)
    make_texts(); json.dump(BOXES, open('work/text_boxes.json', 'w', encoding='utf-8'), indent=1); layouts()
    for c in CUTS:
        apply_letterbox(c)
    try:
        _crop_recs = assert_cuts_ok(CUTS, [os.getcwd(), REEL_DIR], out_w=SEG_W, out_h=SEG_H)
    except CropQualityError as e:
        sys.exit(f'CROP QUALITY FAIL (V3.4): {e}')
    for c in CUTS: seg(c)
    last = loop_video(); render_audio(); out = render(last)
    if not PREVIEW:
        try:
            ensure_delivery(out, track=CL.get('track'), width=OUTW, height=OUTH)
        except RuntimeError as e:
            sys.exit(f'ENCODE QUALITY FAIL (V3.4): {e}')
        q = quality_fields(out, _crop_recs)
        merge_quality_into_meta(os.path.join(REEL_DIR, 'meta.json'), q)
        print(
            f"V3.4 meta: video_bitrate_mbps={q.get('video_bitrate_mbps')} "
            f"file_size_mb={q.get('file_size_mb')} "
            f"min_crop_width_px={q.get('min_crop_width_px')} "
            f"max_zoom_factor={q.get('max_zoom_factor')}"
        )
    print(os.path.join(os.getcwd(), out))
    if A.final1080:
        _cmd = [sys.executable, os.path.join(REPO, 'tools', 'reel_gate.py'), 'reel', '--video', os.path.join(os.getcwd(), out), '--cutlist', CLP]
        if A.channel: _cmd += ['--channel', A.channel]
        _rc = subprocess.run(_cmd).returncode
        if _rc != 0:
            print('REEL GATE FAIL: 원영(QC) 호출 금지. 위 오류를 고쳐 다시 렌더할 것.', file=sys.stderr); sys.exit(2)
        # gate PASS -> 원영 V3.3 QC package (1fps contact sheet + local Whisper STT + applied SRT + sync table + manifest with mp4 path)
        import re as _re
        _m = _re.search(r'_v(\d+)', os.path.basename(out)); _ver = _m.group(1) if _m else str(A.ver)
        _rc = subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'make_qc_package.py'), REEL_DIR, _ver, '--video', os.path.join(os.getcwd(), out)]).returncode
        if _rc != 0:
            print('QC PACKAGE FAIL: 원영에게 넘길 증거 패키지가 없음. tools/make_qc_package.py 오류 해결 후 넘길 것.', file=sys.stderr); sys.exit(3)
