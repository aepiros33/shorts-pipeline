# idolchu-reels 워크스페이스 필수 규칙

이 워크스페이스(`idolchu-reels`)에서 작업을 시작할 때는 **반드시 [rules/OPERATIONAL_RULES.md](rules/OPERATIONAL_RULES.md)를 먼저 읽고 최우선 기준으로 따른다.**

## 핵심 요약 (상세 내용은 `rules/OPERATIONAL_RULES.md` 참조 — V3.5 Quality-First)

1. **단일 파이프라인 운영**: 이 로컬 PC에는 별도 봇(유진·카리나·원영)이 없으며, 단일 에이전트가 `소싱 → 제작/렌더링 → V3.5 게이트 & WONYOUNG_QC 자체 검수 → 업로드 대기` 전 과정을 일괄 수행한다.
2. **절대 금지 사항 (명시적 허락 없이 실행 금지)**:
   - `git commit` / `git push`
   - 파일 삭제
   - 유튜브 업로드 (`tools/yt_upload.py` 등)
   - 기존 게시 영상 수정·삭제
   - 인증 토큰·시크릿 출력
3. **릴 제작/검증 필수 루프 (V3.5)**:
   - 모든 `yt-dlp` 호출은 `tools/ytdlp_safe.py` 사용 (4K 우선, 본계정 쿠키 절대 금지).
   - 0토큰 게이트(`tools/validate_reel_v3.py --sub`, `tools/validate_sourcing.py`)는 **치명 결함(해상도·음량 클리핑·UI 침범·배속/피치 변조·크롭 2.0x 초과·윤리 위반)**만 ERROR로 차단하고, 호흡·길이·자막 공백·검색형 제목/해시태그는 유연하게(WARN) 처리한다.
   - 렌더링 후 반드시 `tools/validate_reel_v3.py --sub` 선실행 → FAIL 시 자체 수정·재렌더 최대 2회, 초과 시 `hold/` 이동 후 보고.
   - PASS 후 `rules/roles_v3_1/WONYOUNG_QC.md` 기준 1차 자체 검수(`qc_review.md`) → 사용자 최종 검수를 위해 `.mp4` 경로, `.srt` 내용, 상단 배너 텍스트를 출력하고 대기.
   - 검수 PASS만으로 자동 업로드 금지. 사용자 명시 지시 시에만 업로드.
