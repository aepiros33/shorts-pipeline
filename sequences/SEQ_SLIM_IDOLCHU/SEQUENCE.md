# SEQ_SLIM_IDOLCHU — `@idolchu_tv` 슬림 실전 제작 시퀀스 (V3.5 로컬 PC 기준)

> **목적**: `SEQ_1107_IU_STYLE`의 강점(**문제→반전→펀치 1줄 서사 · 원문 100% 사실 검증 · 깔끔한 하드컷 · 육안 시트 검수**)만 남기고, 불필요한 중간 문서(20+ 파일)·구 리눅스 경로·기계적 대본 공식(A-1/B-1/B-2)·무의미한 비차단 검사를 제거한 **음성 포함(`유형 B`) 실전용 시퀀스**.
> **오디오 원칙**: 기존 11/07 무음(`-an`) 방식을 폐지하고, **모든 최종 영상(`.mp4`)에 원본 육성·현장음·라이브 음성을 반드시 포함**한다.
> **우선순위**: 치명 결함 차단 기준은 [rules/OPERATIONAL_RULES.md](../../rules/OPERATIONAL_RULES.md) (V3.5) 및 `tools/validate_reel_v3.py`가 최우선(SSOT).

---

## 환경 및 고정 경로 (Windows 로컬 PC)

| 항목 | 값 |
| :--- | :--- |
| 워크스페이스 | `C:\workspace\idolchu-reels` |
| 작업 폴더 | `reels\YYYYMMDD_<slug>\` (텍스트·메타) / `media\YYYYMMDD_<slug>\` (영상·소스, git 제외) |
| 워터마크 | `@idolchu_tv` (`face_safe` 프리셋: `cy=236`, `68px`, 워터마크 `80, 105`) |
| 렌더러 | `karina\template\build.py` (`libx264 -preset slow -crf 17` + `AAC 48kHz` 음성 포함, 단일 패스) |
| 오디오 정책 | **음성 필수 포함** (무음 `-an` 금지 · `-14 LUFS` 목표 · True Peak `≤ -1.0 dBFS` · 배속/피치 변조 금지) |
| 다운로드 | `tools\ytdlp_safe.py` (4K 우선, 본계정 쿠키 절대 금지) |
| 0토큰 게이트 | `tools\validate_sourcing.py` / `tools\validate_reel_v3.py --sub` |
| 구글 드라이브 | `아이돌츄tv_1` (`1R354KOtfKcZrI1wP9_5ARFxIVuA5s21h`) |

---

## 모델 분업 세팅 (Model Routing — 스토리 선행 원칙) & 자막 서식 기본값

> 설정 SSOT: [model_routing.json](model_routing.json) · 호출 래퍼: `tools\run_model_step.py`
> **핵심 원칙 (Story-First)**: 영상을 먼저 모아 뉴스 앵커 멘트에 자막을 맞추지 않는다. **스토리라인과 컷별 필요 장면(샷 리스트)을 Claude Opus 5.5 (High)로 먼저 완성한 뒤**, 그 스토리에 딱 맞는 아티스트 본인 영상(4K 라이브·콘서트 비하인드·자컨·인터뷰·직캠)을 Gemini 4 Neon (High)이 소싱·편집한다. **뉴스 화면은 꼭 필요한 증거 0~1컷 이내로 최소화**한다.

| 순서 | 담당 영역 | 지정 모델 (`agy models` ID) | 수행 작업 |
| :--- | :--- | :--- | :--- |
| **1단계** | **주제 선정 & 팩트체크** | **Gemini 4 Neon (High)** (`gemini-4-neon-high`) | 1줄 이슈 팩트 검증, `posted_log.md` 중복·48h 체크 |
| **2단계** | **스토리 선행 설계 & 카피** | **Claude Opus 5.5 (High)** (`claude-opus-5-5-high`) | 스토리라인(문제→반전→펀치), **컷별 필요 장면(샷 리스트)**, 상단 배너(`headline`), 하단 자막(`subs`), 유튜브 제목·해시태그(`yt_title.txt`), 고정 댓글(`comment.txt`) |
| **3~5단계** | **맞춤 4K 소싱 & 영상 제작·검수** | **Gemini 4 Neon (High)** (`gemini-4-neon-high`) | 샷 리스트에 맞는 아티스트 공식·무대·비하인드·예능 4K 소스 소싱(뉴스 0~1컷 제한), `sourcing_gate.json`, Whisper STT·타임코드 정밀 맞춤, `cutlist.json` 조립·오디오 믹싱, `build.py` 렌더·0토큰 게이트, 컨택트시트 육안 검수 |

### 실행 방식
- **단일 세션 자동 분업 (기본)**: 1단계 팩트 정리 직후(영상 다운로드 전), `python tools\run_model_step.py --role copywriter --prompt-file <story_prompt.md> --out <storyboard.json>`으로 `claude-opus-5-5-high`에게 **스토리라인·샷 리스트·배너·자막·제목·댓글**을 먼저 받는다. 그다음 샷 리스트에 맞춰 4K 영상을 소싱·편집·렌더링한다.
- **멀티 에이전트(`/teamwork`) 실행 시**: `video-pd` 워커를 `gemini-4-neon-high`로, `copywriter` 워커를 `claude-opus-5-5-high`로 고정 배정한다.

### 기존 자막 서식 기본값 (`build.py` 기존 서식 그대로 유지)
- **`subtitle_style`**: `"blackbox"` (`GmarketSansBold` `64px`, 반투명 검정 둥근 박스 `alpha 190`, `cy=1390`, `[대괄호]` 노란색 `#FFE500` 강조)
- **`distinct_sub_styles`**: `true` (예능·인터뷰·대사형 Track 2/1 기준 — `dialogue`는 크림색 말풍선 + 주황 화자 태그 `cy=1320`, `context`는 검정 반투명 박스 `cy=1415`)
- **`overlay_layout`**: `"face_safe"` 기본 (`68px`, `cy=236`, 워터마크 `80, 105`) / 필요 시 `"classic"` (`80px`, `cy=340`) 선택 가능

---

## 1단계: 소재 선정 (3분 컷)

필수 통과 조건 (4가지만 확인):
1. **1줄 서사**: `문제(호기심) → 반전 → 펀치`가 한 줄로 설명될 것
2. **안전성**: 루머·학폭·열애설·인성논란·비하·성적 대상화 **즉시 탈락**
3. **중복 방지**: `posted_log.md` 동일 소스 금지 + 동일 아티스트 **48시간 간격**
4. **편성 균형**: 무대(Track 3) 연속 편중 지양 — 비무대(예능·인터뷰·자컨·라방, Track 2/1) 교차 편성 권장

- **산출물**: `reels\YYYYMMDD_<slug>\candidate.json` (후보 5개 서류 작성 생략 → 최종 채택 1건 + 출처 URL만 기록)
- **검증**: `python tools\validate_sourcing.py --candidate candidate.json` → `PASS`

---

## 2단계: 4K 확보 & 구간 확정

- `tools\ytdlp_safe.py`로 4K(또는 최고 화질) 다운로드 (쿠키 미사용).
- **독립 소스 2개 이상 권장** (단일 공식 4K 영상 불가피 시 변형적 편집·배너·리듬 컷으로 보완).
- **가로 16:9 소스 크롭 기준 (과도한 블러 금지)**: 하단 방송 자막을 잘라낼 때도 좌우 불필요한 여백을 함께 크롭해 세로 높이 **`950~1080px` 이상(화면의 50%+)**을 확보하고(`dest: [0, 320, 1080, 1020]` 등), 확대 배율은 `1.8배` 이하로 유지한다.
- 대사가 핵심인 Track 2/1은 Whisper STT로 실제 발화 초 단위 확인 → **화면 인용 문장·숫자 100% 원문 일치**.

---

## 3단계: 대본 & `cutlist.json` 작성 (기계적 템플릿 폐지)

`message_brief.md` / `evidence_map.md` / `deskcheck.md` 중복 작성 없이 **`cutlist.json` 1개에 대본·소스·타임코드·출처를 통합**한다.

- **길이 (트랙별 자율)**: Track 1 `16~28s` / Track 2 `14~28s` / Track 3 `14~24s`
- **0초 훅**: 첫 `1.2~1.5s`에 가장 궁금한 장면·대사로 바로 진입 (암전 `Luma ≤ 18`·0.5초 초과 무음 금지)
- **자막 원칙**:
  - **금지**: 기계적 복붙 공식(`~했다고?`, `이게 진짜 클래스지`, 억지 `A vs B 투표 유도`), 속 빈 AI 찬사 도배, 배너 그대로 복붙, 유니코드 그림 이모지(`😭` 등 깨짐)
  - **권장**: 한 줄 한글 13자 이내(16자 초과 ERROR), 최대 2줄, 실제 팬·시청자 구어체 + 텍스트 이모티콘(`ㅋㅋ`, `ㅠㅠ`, `;;`) + 핵심어 `[대괄호]` 강조 1곳
  - **호흡**: 하드컷 위주. 대사가 바로 나오는 컷은 1.5초 이전 자막 허용, 보컬/댄브 클라이맥스는 무자막 호흡 허용
- **엔딩**: 대사 펀치라인·마침표 지점에서 깔끔하게 종료 (`loop: false`, 0.2초 오디오 페이드아웃)
- **오디오 믹싱 (필수 — 무음 납품 금지)**:
  - **예능·인터뷰(Track 2/1)**: 원본 대사·웃음소리를 그대로 살려 컷별 타임코드와 정확히 동기화한다. 여러 구간을 이어 붙일 때는 `work/premix.wav`에 컷 경계 `15~30ms` 미세 페이드를 적용해 클릭 잡음을 없앤다.
  - **무대·라이브(Track 3)**: 0초 훅 이후 본편은 연속 라이브 음원 베드를 유지하고, 음악 난도질(1~2초 오디오 점프 4회 이상)을 금지한다.
  - **공통 규격**: 0.5초 초과 무음 시작 금지, `loudnorm (-14 LUFS)` + 리미터 적용, 배속·피치 변경 절대 금지.
- **배너 / 제목**:
  - 상단 배너: 2줄, 줄당 12자/총 22자 권장 (`face_safe`로 얼굴 가림 방지)
  - 유튜브 제목(`yt_title.txt`): 본문 10~35자 + 해시태그 2~5개 (`#Shorts` 포함 권장)
  - 고정 댓글 문구(`comment.txt`): `0:XX` 타임스탬프 포함 권장 (자동 댓글 금지, 드라이브 보관)

---

## 4단계: 단일 패스 렌더링 & 0토큰 게이트

- `python karina\template\build.py cutlist.json --media <media_dir> --final1080 --ver 1`
  - `.mp4` 1종만 최종 산출 (`.mov` 중복 파일·`x_post.txt`·`cover_alt` 생성 생략)
- `python tools\validate_reel_v3.py --track <track> --meta meta_v1.json --cutlist cutlist.json --sub <srt> --mp4 <mp4>`
- **4단계 검증 체크**: 오디오 트랙 존재·온셋(`≤ 0.5s`)·음량 클리핑·Whisper STT 대사 싱크까지 `validate_reel_v3.py --sub`로 자동 확인한다.
- **FAIL 시**: 치명 결함만 수정 후 재렌더 (**최대 2회**, 초과 시 `hold/` 이동 후 보고)

---

## 5단계: 육안 시트 검수 & 사용자 최종 승인 대기

- OpenCV/YuNet 자동 얼굴 겹침 검사는 생략하고, **1초 컨택트시트(`contact_sheet_1s.jpg`)를 직접 눈으로 확인**한다:
  1. 0초 훅 시선 고정 및 암전 없음
  2. 상단 배너·하단 자막이 얼굴·눈·원본 자막을 가리지 않는지
  3. 인용 대사·수치 원문 일치 + 오탈자 없음
  4. 엔딩 마침표 깔끔함 + 음량 클리핑 없음
- `qc_review.md`에 간결한 1차 검수 기록을 남긴 뒤, 사용자에게 **`.mp4` 경로 · `.srt` 전문 · 상단 배너 텍스트**를 출력하고 대기한다.
- **절대 금지**: 사용자 명시 지시 없이 구글 드라이브/유튜브 업로드, `git commit`/`push`, 파일 삭제.

---

## 최종 작업 폴더 산출물 (슬림 6종)

```text
reels\YYYYMMDD_<slug>\
  candidate.json      # 소재·출처
  cutlist.json        # 대본·타임코드·자막·배너 통합
  yt_title.txt        # 유튜브 제목 + 해시태그
  comment.txt         # 고정 댓글 문구 (0:XX)
  reel_gate_vN.json   # 0토큰 게이트 PASS 로그
  qc_review.md        # 1차 자체 육안 검수 기록
```
