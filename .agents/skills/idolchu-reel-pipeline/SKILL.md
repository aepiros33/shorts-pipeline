---
name: idolchu-reel-pipeline
description: >-
  @idolchu_tv V3.5 슬림 릴 제작 파이프라인(SEQ_SLIM_IDOLCHU) 실행 가이드.
  스토리 선행(Story-First) 원칙으로 주제·팩트 확정 후 Claude Opus 5.5 (High)가
  스토리라인·샷 리스트·제목·배너·자막을 먼저 쓰고, Gemini 4 Neon (High)이
  아티스트 본인 4K 영상 위주(뉴스 0~1컷 제한)로 맞춤 소싱·편집·렌더·검수할 때 사용한다.
---

# `@idolchu_tv` 슬림 릴 제작 파이프라인 (Story-First 모델 분업)

이 워크스페이스(`C:\workspace\idolchu-reels`)에서 새 릴을 기획·제작할 때 아래 순서와 기준을 따른다.

## 1. 기준 문서 (우선순위)
1. [rules/OPERATIONAL_RULES.md](../../../rules/OPERATIONAL_RULES.md) — 절대 금지 사항 및 V3.5 치명 결함 차단 기준 (SSOT)
2. [sequences/SEQ_SLIM_IDOLCHU/SEQUENCE.md](../../../sequences/SEQ_SLIM_IDOLCHU/SEQUENCE.md) — 슬림 실전 시퀀스
3. [sequences/SEQ_SLIM_IDOLCHU/model_routing.json](../../../sequences/SEQ_SLIM_IDOLCHU/model_routing.json) — Story-First 역할별 모델 고정 및 자막 서식 기본값

## 2. Story-First 실행 순서 & 모델 분업 (필수)

1. **1단계 — 주제 선정 & 팩트체크 (`gemini-4-neon-high`)**:
   - 주제 팩트 검증, `posted_log.md` 48시간/중복 체크.
   - **주의**: 이 단계에서 뉴스 클립에 맞춰 컷을 먼저 짜지 않는다.
2. **2단계 — 스토리라인·샷 리스트·배너·자막·제목·댓글 선행 작성 (`claude-opus-5-5-high`)**:
   - 팩트만 넘겨 `claude-opus-5-5-high`가 **스토리라인 + 컷별 필요한 아티스트 영상(샷 리스트) + 배너 + 자막 + 제목 + 댓글**을 먼저 설계한다:
     ```powershell
     python tools\run_model_step.py --role copywriter --prompt-file <story_prompt.md> --out <storyboard.json>
     ```
   - 뉴스 화면은 **0~1컷(공식 포스터·일정표 등 꼭 필요한 증거 1컷) 이내**로 제한하고, 아티스트 본인 4K 라이브·콘서트 비하인드·자컨·인터뷰·직캠 중심으로 설계한다.
3. **3~5단계 — 스토리 맞춤 4K 소싱 → 편집/렌더/게이트 → 육안 검수 (`gemini-4-neon-high`)**:
   - 샷 리스트에 딱 맞는 아티스트 본인 영상 2개 이상(4K 우선)을 `tools/ytdlp_safe.py`로 확보하고 `sourcing_gate.json` 통과.
   - 실제 영상/오디오(육성·라이브)에 맞춰 타임코드·자막을 미세 조율한 뒤 `build.py --final1080` 렌더링, `validate_reel_v3.py --sub` 0토큰 게이트, 1fps 컨택트시트 육안 검수(`qc_review.md`).
- **`/teamwork` (스웜) 사용 시**: `video-pd`(`gemini-4-neon-high`) + `copywriter`(`claude-opus-5-5-high`).

## 3. 기존 자막 서식 적용 규칙
- `"subtitle_style": "blackbox"` (`GmarketSansBold` `64px`, 반투명 검정 둥근 박스, `[대괄호]` 노란색 강조)
- `"distinct_sub_styles": true` (대사형 Track 2/1에서 `dialogue` 크림색 말풍선 + 주황 화자 태그 / `context` 검정 박스 구분)
- `"overlay_layout": "face_safe"` (기본값; 기존 큰 배너가 필요할 때만 `"classic"`)
- 유니코드 그림 이모지 금지 → 한글 텍스트 이모티콘(`ㅋㅋ`, `ㅠㅠ`, `ㅜㅜ`, `;;`, `...`) 사용.
