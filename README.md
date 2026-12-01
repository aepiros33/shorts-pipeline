# shorts-pipeline

YouTube Shorts / Reels 세로형(`1080×1920@30fps`) 자동 제작·검증 파이프라인 핵심 코어입니다.
**Story-First(스토리 선행)** 원칙으로 `Claude Opus 5.5`가 스토리보드·배너·자막·제목·고정댓글을 먼저 설계하고, `Gemini 4 Neon`이 4K 공식 영상 소싱 → 오디오 믹싱(`-14 LUFS`) → 단일 패스 렌더링(`build.py`) → 0토큰 품질 게이트(`validate_reel_v3.py`) → 1fps 컨택트시트 + Whisper STT 육안 검수(`WONYOUNG_QC`)까지 수행합니다.

## 포함된 핵심 구성

```text
shorts-pipeline/
├── GEMINI.md                                   # 에이전트 진입 규칙
├── .agents/skills/idolchu-reel-pipeline/
│   └── SKILL.md                                # Story-First 실행 스킬
├── sequences/SEQ_SLIM_IDOLCHU/
│   ├── SEQUENCE.md                             # 슬림 실전 제작 시퀀스 (음성 필수)
│   └── model_routing.json                      # 역할별 모델 라우팅 설정
├── rules/
│   ├── OPERATIONAL_RULES.md                    # V3.5 운영·품질 SSOT 규칙
│   └── roles_v3_1/WONYOUNG_QC.md               # 6대 치명타 시각 검수 기준
├── karina/template/
│   ├── build.py                                # 9:16 릴 렌더러 (FFmpeg + Pillow)
│   ├── overlay_layouts.py                      # face_safe / classic 배너 프리셋
│   ├── cutlist_sample.json                     # cutlist.json 작성 예시
│   └── fonts/GmarketSansBold_full.ttf          # 한글 배너·자막 폰트
└── tools/
    ├── ytdlp_safe.py                           # 쿠키 미사용 4K 우선 안전 다운로더
    ├── run_model_step.py                       # 모델 분업 CLI 호출 래퍼
    ├── validate_sourcing.py                    # 소싱 0토큰 게이트
    ├── reel_gate.py                            # 소싱·렌더 게이트 통합 래퍼
    ├── measure_reel.py                         # 해상도·음량·크롭·자막 자동 측정
    ├── cutlist_to_srt.py                       # cutlist.json -> .srt 추출
    ├── crop_quality.py                         # 확대 배율·크롭 화질 검사
    ├── output_quality.py                       # 비트레이트·용량·해상도 검사
    ├── validate_reel_v3.py                     # V3.5 최종 0토큰 게이트
    ├── make_qc_package.py                      # 1fps 컨택트시트 + Whisper STT 패키지
    └── reel_meta.py                            # drive_meta.json 생성 유틸
```

## 사전 요구 사항

- **Python 3.11+**
- **FFmpeg / FFprobe** (`PATH` 등록 필수)
- 선택: `agy` CLI (Story-First `run_model_step.py` 모델 분업 호출 시)

## 설치

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 기본 제작 흐름

1. **소싱 게이트 통과**
   ```powershell
   python tools\validate_sourcing.py --candidate reels\<slug>\candidate.json --posted-log posted_log.md
   ```
2. **Story-First 스토리보드 작성 (Claude Opus)**
   ```powershell
   python tools\run_model_step.py --role copywriter --prompt-file reels\<slug>\story_prompt.md --out reels\<slug>\storyboard.json
   ```
3. **4K 원본 영상 다운로드 (본계정 쿠키 금지)**
   ```powershell
   python tools\ytdlp_safe.py "<YOUTUBE_URL>" -f "bestvideo[height<=2160][ext=mp4]+bestaudio[ext=m4a]/best" --merge-output-format mp4 -o media\<slug>\src\clip.mp4
   ```
4. **최종 렌더링 + V3.5 게이트 + 1fps QC 패키지 자동 생성**
   ```powershell
   python karina\template\build.py reels\<slug>\cutlist.json --media media\<slug> --final1080 --ver 1
   ```
5. **1fps 컨택트시트(`contact_sheet_1fps.jpg`) & `sync_table.md` 육안 검수 후 `qc_review.md` 기록**
