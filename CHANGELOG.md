# Changelog

사용자 관점의 판별 변경 내역입니다. 가장 최신 판이 맨 위에 오며, 날짜는 해당 배포 태그(태그가 없는 판은 판 번호를 올린 커밋) 기준입니다.

## [0.1.13] - 2026-12-30

옛 git 클론 폴더에서 플러그인으로 바꾸는 경우, 기존 `.env.local`·로그인 파일·계정 경고 잠금·옛 Threads 쿠키 파일을 `~/.sipher`(또는 `$SIPHER_HOME`)로 덮어쓰지 않고 옮겨야 합니다(README의 이관 안내 참조).

### 새로 되는 것

- **3벤더 공용 플러그인**: Claude Code · Codex · Antigravity가 저장소 하나(`skills/sipher/SKILL.md` 및 플랫폼별 매니페스트, 자동 실행 훅 0건)를 플러그인으로 설치·업데이트할 수 있습니다.
- **공유 설정·잠금 및 가상환경(`SIPHER_HOME`, 기본 `~/.sipher`)**: 플러그인 판이 올라가 캐시 폴더가 바뀌어도 `.env.local`·로그인 파일·동시 실행 잠금(`facebook-aside.lock`·`instagram-aside.lock`)·계정 경고 잠금(`instagram-account-warning.lock`)이 유지되고 세 에이전트가 같은 잠금을 공유합니다. 공유 가상환경 준비 옵션(`--venv-dir` / `-VenvDir`)과 의존성 누락(`ModuleNotFoundError`) 시 설치 명령 안내 후 종료 코드 1로 끝나는 복구 안내를 추가했습니다.
- **플러그인 이관 및 세션 저장 안내**: 옛 폴더에서 플러그인으로 옮기는 PowerShell · Bash 단계별 안내와 `INSTAGRAM_SESSION_FILE` 홈 `.sipher-auth/` 저장 안내를 README에 추가했습니다.
- **업데이트 로그 및 배포 검사**: `CHANGELOG.md`를 신설하고, 배포 묶음 생성 시 `CHANGELOG.md` 포함 여부와 맨 위 판 번호가 `VERSION`과 일치하는지 검사합니다.

### 바뀐 것

- **Threads 로그인 기본 경로**: `THREADS_COOKIES_FILE`과 `SIPHER_HOME`이 모두 비어 있을 때 기존 `adapters/threads/threads_cookies.json`이 이미 있으면 그대로 쓰고, 없으면 `~/.sipher/.sipher-auth/threads_cookies.json`에 저장·조회합니다(`SIPHER_HOME` 명시 시 `$SIPHER_HOME/.sipher-auth/threads_cookies.json`). `--login` 실행 시 부모 폴더가 없으면 자동으로 만듭니다.
- **기존 설정·잠금 호환**: `SIPHER_HOME` 미설정 시에는 기존 저장소의 `.env.local`을 계속 읽고, Instagram 계정 경고 잠금은 홈과 현재 루트 양쪽을 모두 검사해 어느 한쪽이라도 있으면 세션 요청을 차단합니다.
- **Facebook 수집 방식**: 기본 경로가 단일 페이지 방문으로 일반 글과 릴스 전체 댓글·답글을 수집하며(`--limit` 지원), 로그인·보안 확인(캡차)·계정 경고·일시 차단 화면이 감지되면 즉시 중단하고 기본 경로와 `--collector aside`가 `facebook-aside.lock`을 공유해 동시 실행을 직렬화합니다. `--collector aside`의 릴스 댓글 수집은 `aside mcp` 단일 세션·단일 탭 분할 읽기(지연 렌더링 댓글 패널 대기, 16KiB 묶음 전송, `clickMore` 15초 대기·스피너 유예·1회 재시도)로 바뀌었으며, 유한 `--limit` 지정 시 최상위 댓글에만 한도를 적용하고 화면에 이미 펼쳐진 답글까지 건너뛰고 접힌 답글을 펼치지 않습니다.
- **Instagram 경고 감지 확대**: HTTP 200 HTML 응답 안에 실린 계정 경고·로그인·체크포인트 화면 감지 범위를 넓혔습니다.
- **문서·설정 설명 정리**: README 두 벌의 메인 소개를 SNS·웹 수집과 문서·OCR·음성/영상 Markdown 통합 변환 두 축으로 다시 쓰고, `.env.example`의 Threads 설명 및 `SIPHER_ASIDE_EXE`·`naver_blog`·`ffmpeg` 설명을 실제 동작에 맞췄습니다.

### 고친 것

- **Facebook `click_see_more` 및 부분 묶음 집계**: `click_see_more`가 링크로 이탈하던 문제를 막고 포커스 본문 더보기를 격리했습니다. 릴스 댓글 부분 묶음 실패 시에도 이미 받은 댓글을 `partial`로 보존하고 `top_level_count`·`expanded_reply_count`를 실제 수신 목록으로 재계산합니다(`collapsed_reply_threads`는 `null`).
- **Markdown 댓글 수 표기**: 댓글 목록에 비정상 원소가 섞였을 때 댓글 수 표기가 실제 렌더링과 어긋나던 문제를 고쳤습니다.
- **일반 웹 본문 표시 판정 보강**: `0.1.12`의 「본문 껍데기만」 표시 수정을 보강해, 응답 원문·렌더 결과 양쪽과 쿠키 차단 여부까지 모두 검증된 렌더가 정적 글보다 길어지지 않았을 때만 의심을 해제하도록 고쳤습니다(짧은 차단·동의 화면과 미검증 응답은 반증에서 제외).

## [0.1.12] - 2026-12-25

### 새로 되는 것

- **Facebook Aside 선택 경로**: `--collector aside`로 Aside 브라우저를 통해 단일 게시물을 쿠키 파일 없이 읽는 경로를 추가했습니다(기본 수집 방식은 유지).

### 바뀐 것

- **일반 웹 본문 추출 및 실패 처리**: `nav`·`header`·`footer`·`aside` 메뉴·바닥글을 본문에서 제외하고, 수집 실패 시 파일을 저장하지 않고 종료 코드 1로 끝나도록 바꿨습니다. 관련 한계 안내도 추가했습니다.
- **Markdown 출력**: 작성자 후속글(`author_thread[]`), 인용 포스트(`quoted[]`), 웹 후속 페이지 본문, 목록 항목(`items[]`)을 함께 싣고, 실패하거나 건너뛴 단계를 꼬리말에 표시합니다.

### 고친 것

- **일반 웹 파싱·판정**: 닫는 태그 누락·불일치 및 `noscript`·`template` 내부 태그 때문에 본문을 잃던 문제, 정상 페이지를 확인 화면으로 오판하던 문제, 2xx 검증 렌더가 더 긴 글을 내지 못할 때 「껍데기만」으로 잘못 적던 문제를 고쳤습니다.

## [0.1.11] - 2026-12-23

### 새로 되는 것

- **TikTok 단축 링크 및 원인 분류**: 공유용 단축 링크(`vm.tiktok.com`·`vt.tiktok.com`·`tiktok.com/t/…`)를 받고, `403`·`429` 등 실패 원인을 오류 문구에 분류해 적습니다.
- **Facebook 주소 지원 확대**: 릴스(`/reel/<번호>`)와 그룹 글(`/groups/<그룹>/permalink/<번호>`) 주소를 지원합니다.
- **설치 안내 표**: 별도로 설치해야 하는 도구를 README의 「따로 설치할 것」 표로 정리했습니다.

### 바뀐 것

- **문서 정합**: 공개 문서를 실제 동작에 맞췄습니다.

### 고친 것

- **TikTok `403` 재시도**: 간헐적인 HTTP `403`을 자동으로 재시도(기본 4회)하도록 고쳤습니다.
- **Facebook 릴스 본문**: 릴스 본문에 펼친 설명과 작성자 이름을 싣고, 링크 버튼 오클릭 방지 및 본문 잘림 경고를 추가했습니다.
- **Windows 설치 스크립트**: `setup.ps1`이 Windows 기본 PowerShell 5.1에서 동작하도록 고쳤습니다.

## [0.1.10] - 2026-12-18

### 바뀐 것

- **Instagram 기본 수집 경로**: 기본 경로를 로그인된 Aside 브라우저(`--collector aside`: 읽기 전용, 쿠키 없는 원본 미디어 1회 내려받기, `ffmpeg` 무손실 DASH 결합, 동시 1건·최소 간격·시간당 상한 자체 제한, 경고·로그인·차단 시 즉시 중단)로 전환하고, 기존 `instaloader` 쿠키 경로는 `--collector instaloader` 명시 선택(자동 폴백 없음)으로 분리했습니다.
- **문서 정비**: 공개 README·`.env.example`·도움말을 새 Instagram 기본 경로와 실제 동작에 맞게 맞췄습니다.

## [0.1.9] - 2026-11-18

### 새로 되는 것

- **Instagram 계정 경고 보호**: 세션 요청이 계정 경고(`feedback_required`·spam·429·checkpoint·로그인 강제)를 받으면 `.sipher-auth/instagram-account-warning.lock`을 남기고 파일을 지울 때까지 세션 요청을 차단합니다.
- **TikTok Aside 선택 경로**: Aside 브라우저로 캡션과 보이는 댓글을 읽기 전용으로 수집하는 `--collector aside` 경로를 추가했습니다(미디어 미다운로드).

### 바뀐 것

- **전사 언어·품질 필터**: 전사 언어를 `SIPHER_LANG`에서 분리해 기본 자동 감지로 바꾸고(`SIPHER_TRANSCRIBE_LANG`으로 강제 지정 가능), 로컬 전사 `.srt`의 묶음 반복 환각(같은 글 3구간 이상·평균 0.2초 미만)을 첫 구간만 남기고 거릅니다.

### 고친 것

- **Facebook 릴스 DASH 트랙**: 최종 주소의 릴스 ID와 일치하는 영상·음성 트랙만 골라 받도록 고쳤습니다.

## [0.1.8] - 2026-10-24

### 새로 되는 것

- **Facebook 메타 및 자동 인증**: 인증 모드 자동 선택과 `post_kind`·`post_video_count`(중첩 댓글 영상 제외) 메타 필드를 추가했습니다.
- **OCR 시간 제한**: 연달아 2번 시간 초과한 provider를 해당 게시물 동안 건너뛰고(`timeout_skipped`), 게시물 단위 전체 마감(`OCR_POST_DEADLINE`)을 추가했습니다.
- **전사 상태·품질 기록**: 시도 여부·실패 이유·오디오 없음·말 없음 라벨(`no_audio`·`no_speech`·`not_requested`)과 `transcript_errors`·`transcript_quality`(Groq 구간 신호 및 환각 문구 제거)를 기록합니다.

### 바뀐 것

- **Threads 제한 글 및 쿠키 형식**: 로그인해야 보이는 제한된 글을 일반 `root_not_found` 대신 `content_restricted`로 구분해 알리고, 쿠키 파일을 Playwright JSON·브라우저 확장 JSON·넷스케이프 `cookies.txt` 세 형식으로 받습니다.
- **TikTok 오류 안내**: 빈 메타 오류에 `gallery-dl`이 보고한 원인(`kind`)을 기존 문구 뒤에 덧붙입니다.
- **로그인 파일 위치**: 어댑터 쿠키·세션 파일 위치를 `.sipher-auth/` 규칙으로 통일했습니다.

## [0.1.7] - 2026-10-07

### 새로 되는 것

- **X(구 트위터) 어댑터**: `gallery-dl` 기반으로 원글·이어쓰기(`author_thread[]`)·인용 포스트(`quoted[]`)·저자 대댓글·타인 답글을 분리하고, 만료 쿠키 `AuthRequired` 처리, `media_files[]` 실측 크기·`origin`, 게시 시각(`created_at_utc`)을 지원합니다.
- **Threads 게시 시각 보존**: 결과 JSON과 댓글에 원래 게시 시각(`created_at_utc`)을 보존합니다.
- **배경음 격리**: 사진·카드뉴스·캐러셀 같은 시각 우선 게시물의 배경음을 전사하지 않고 `skipped_ambient_audio`로 분리합니다.
- **OCR 실패 원인 기록**: 실패한 이미지의 원인을 `meta.ocr_errors`에 남깁니다.

### 바뀐 것

- **OCR·다운로드 안전성**: 미디어 폴더 생성 실패 시 메타 보존, 유료 폴백 동의 질문 시간 제한, 대기 예산 게시물 단위 적용, 전건 성공 시에만 `done` 기록으로 바꿨습니다.

### 고친 것

- **Threads 수집 복구**: 변경된 내장 JSON 구조에서 원글·연속글·댓글 수집을 복구했습니다.

## [0.1.6] - 2026-09-26

### 바뀐 것

- **OCR 로스터 설정화**: `.env.local`의 `OCR_CANDIDATES`·`OCR_JUDGES` 로스터 설정 기반으로 전환했습니다.

### 고친 것

- **Gemini OCR 응답 파싱**: 생각 채널 조각이 OCR 결과로 섞이던 결함을 고쳤습니다.
- **Instagram 경로 우회**: 동작하지 않는 `doc_id` 경로를 `instaloader` iPhone 경로로 우회했습니다.

## [0.1.5] - 2026-09-02

### 고친 것

- **공개판 정리**: Threads 시험 파일이 외부 경로 없이 독립 실행되도록 정리했습니다.

## [0.1.4] - 2026-09-02

### 고친 것

- **Threads 후속글 순서**: 원글 작성자 후속글(`author_thread[]`)을 발견 순서가 아니라 출처 게시 시각순으로 유지하도록 고쳤습니다(시각이 같거나 없으면 발견 순서 유지).

## [0.1.3] - 2026-08-29

### 바뀐 것

- **Threads 안내 보강**: `partial` 결과 안내 문구와 CLI 도움말·문서를 보강했습니다.

## [0.1.2] - 2026-08-28

### 새로 되는 것

- **Threads 후속글·예산 보고**: 접힌 rich-text 후속글을 보존하고, continuation 시간 예산 초과 시 확보한 결과를 정직한 `partial` 상태로 보고합니다.

## [0.1.1] - 2026-08-27

### 바뀐 것

- **Threads 기본 모드**: 기본 수집을 작성자 연속글 중심의 빠른 수집 모드로 바꿨습니다(전체 댓글 크롤은 명시 옵션).

## [0.1.0] - 2026-08-27

### 새로 되는 것

- **첫 공개 버전**: `VERSION` 파일과 배포 스크립트(`make-dist.ps1`·`make-dist.sh`)로 공개 버전을 시작했습니다.
- **핵심 구성**: Threads · YouTube · Facebook · Instagram · TikTok · 네이버 블로그 · 일반 웹 2-tier · 로컬 파일(문서 MarkItDown·비전 OCR·음성 전사)을 단일 정규화 스키마와 Markdown/JSON 출력으로 묶는 CLI, 무료 비전 OCR writer→judge 앙상블, 로컬→무료 Groq 전사 사다리, OS locale 자동 감지(`SIPHER_LANG`), LITE/FULL 설치 프로필을 제공합니다.
