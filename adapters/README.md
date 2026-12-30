# Sipher Adapters — 독립 스크래퍼 도구 모음

이 디렉토리의 각 폴더는 **sipher와 별개로도 동작하는 독립 스크래퍼 도구**다. sipher의 두 축 가운데 **SNS·웹 URL 수집**을 맡으며, `core` 라우터가 어댑터로 호출한다(로컬 문서 MarkItDown 변환·비전 OCR·음성 전사·Markdown 렌더링은 `core`가 담당한다 — 전체 안내: [README.ko.md](../README.ko.md) · [README.md](../README.md)). 각 어댑터는 자기 CLI 진입점과 의존성을 가진다.

> 설계 의도: 각 어댑터는 **같은 경계**(`fetch(url) -> 정규화 JSON`)를 유지한다. `core`가 이 결과에 비전 OCR·음성 전사를 보강하고 Markdown(`.md`) 또는 JSON으로 내보내므로, SNS·웹 수집 결과와 로컬 문서·이미지·미디어 변환 결과가 하나의 출력 구조로 합쳐진다. threads · instagram · naver_blog는 파일 내려받기 등에 `core`의 공용 함수를 쓰고, instagram과 facebook의 `--collector aside` 경로는 공용 Aside 실행·제한 계층을 함께 쓴다.

## 어댑터 목록

| 어댑터 | 출처(기반) | 고유값 | 상태 |
|---|---|---|---|
| [`facebook/`](facebook/) | **자체 작성(First-party, MIT)** `fb_scrape_playwright.py` + `fb_image_refetch.py` + `fb_video_refetch.py` | 풀사이즈 사진(`--deep`이면 사진 묶음 페이지까지) + 릴스 영상/음성 + 일반 글 전체 댓글/답글·릴스 댓글 패널 수집(`--limit` 선택; 릴스는 최상위 댓글 기준이며 유한 `--limit` 지정 시 이미 펼쳐진 답글까지 건너뛰고 접힌 답글도 펼치지 않음, 단일 페이지 방문·동시 실행 직렬화 잠금·로그인/경고/캡차 즉시 중단) / 선택(`--collector aside`): 자체 작성 `aside.py`·`aside_mcp.py`로 로그인된 Aside 브라우저에서 글 1건(일반 글은 초기 데이터 첫 댓글, 릴스는 단일 탭 분할 읽기 댓글/답글 패널; 유한 `--limit` 지정 시 최상위 댓글만 반환하고 답글 제외·미펼침) 읽기 | 구현+라이브 검증 |
| [`naver_blog/`](naver_blog/) | **자체 작성(First-party, MIT)** `naver_blog_scrape.py` | 글 한 건의 본문 + 메타 + 네이버가 내주는 가장 큰 크기의 이미지, 블로그 전체 목록 수집은 전용 CLI `scrape` (순수 표준 라이브러리) | 구현+라이브 검증 |
| [`youtube/`](youtube/) | vendored 없음 — [yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)(pip, Unlicense) 얇은 래핑 | 설명란·메타·미디어 + `--from-start`(라이브 처음부터) + 라이브 채팅 replay(전용 CLI `--with-chat`) + 자막 글(sipher 설치에 포함, 이 어댑터만 쓰면 `youtube-transcript-api`를 따로 설치) + 첫 댓글(`youtube-comment-downloader`를 따로 설치했을 때, 명령은 [README 「따로 설치할 것」](../README.ko.md#따로-설치할-것)). **MCP 비의존, 100% pip(Unlicense/MIT)** | 구현+라이브 검증 |
| [`threads/`](threads/) | [vdite/threads-scraper](https://github.com/vdite/threads-scraper) fork(vendored, MIT) — [우리 fork](https://github.com/stepbyjason-lab/threads-scraper) | 기본은 fast 원글 작성자 수집 + rich-text·후속글 보존. `author_thread[]`는 출처 시각이 있을 때 원글 작성자의 게시 시간순이며, continuation은 stderr progress와 45초 예산 뒤 `partial` 결과를 제공. 타인 댓글은 `--all-comments`, 조건부 deep은 `--auto`, reply tree 크롤은 `--deep`(기본 최대 100쪽) | 구현+라이브 검증 |
| [`instagram/`](instagram/) | 기본 경로: `aside` CLI(로그인된 Aside 브라우저, 읽기 전용) / 명시 선택(`--collector instaloader`): [instaloader/instaloader](https://github.com/instaloader/instaloader)(pip, MIT) | 캡션·첫 댓글·원본 사진/릴스·메타. 기본 `aside`는 무쿠키 원본 미디어 1회 내려받기(DASH 무손실 `ffmpeg` 결합)·단일 URL 1건·자체 3종 제한(동시 1건/최소 15초 간격/시간당 10건)·첫 경고/로그인/차단 즉시 중단(`aside` 미설치·미로그인 시 `--collector instaloader` 명시 선택, 자동 폴백 없음) | 구현+라이브 검증 |
| [`tiktok/`](tiktok/) | vendored 없음 — [mikf/gallery-dl](https://github.com/mikf/gallery-dl)(pip, **GPL-2.0**) subprocess 직접 호출(경계라 전파 없음, §라이선스 원칙 참조) / 선택(`--collector aside`): Aside 브라우저 읽기 전용(미디어 미수집) | 캡션(desc)+통계+메타, 영상·사진 다운로드, 단축 링크(`vm.`·`vt.`·`/t/`) 지원, `--collector aside` 옵트인(캡션+보이는 댓글 최대 20개, 로그인·캡차·계정 경고 시 즉시 중단) | 구현+라이브 검증 |
| [`x/`](x/) | vendored 없음 — [mikf/gallery-dl](https://github.com/mikf/gallery-dl)(pip, **GPL-2.0**) subprocess 직접 호출(tiktok과 같은 방식) | 원글·저자 이어쓰기(`author_thread[]`)·인용 포스트(`quoted[]`, 아티클 제목·표지·이미지)·저자 대댓글·타인 답글(상한 `max_replies`, 기본 100)·영상/사진 원본. **로그인 쿠키 필수**(`X_COOKIES_FILE`, 없으면 `AuthRequired` 오류) | 구현+라이브 검증(로그인 쿠키) |
| [`web/`](web/) | `web/engine/`만 vendored — [fivetaku/insane-search](https://github.com/fivetaku/insane-search)(MIT) | 7플랫폼 host 미매칭 시 **범용 폴백**. Tier1(curl_cffi WAF 그리드, engine 내장 SSRF 방어) + Tier2(Python playwright JS-render, SSR 껍데기 의심 시 자동 승격, Google Chrome 필요) + 같은 사이트의 다음 페이지 수집(기본 3쪽, 최대 10쪽) | 구현+라이브 검증 |

## 공통 규약

- **출력:** sipher 정규화 스키마 1종 — `{ source, platform, body_text, comments[], ocr_text[], transcript, media_paths[], meta }` (threads·x는 `author_thread[]`, x는 `quoted[]`, web은 `pages[]`·`items[]`를 더 반환). 로컬 파일 입력(`core/local.py`)도 같은 8키 스키마(`platform: "local"`)를 반환한다.
- **설정·로그인 파일·공유 잠금(`SIPHER_HOME`):** 모든 설정(`.env.local`)과 인증·잠금 디렉터리(`.sipher-auth/`) 경로는 `core/paths.py` 한 곳에서 정한다. `SIPHER_HOME` 환경변수가 설정되면 그 폴더 아래만 쓰고, 미설정 시 기본 홈은 `~/.sipher`다. `.env.local`은 `SIPHER_HOME` 미설정이고 현재 sipher 루트(저장소·플러그인 루트)에 `.env.local`이 이미 있으면 기존 호환을 위해 그대로 쓰고, 없으면 `~/.sipher/.env.local`을 쓴다. 로그인이 필요한 어댑터는 쿠키·세션 파일 경로를 해당 `.env.local`(없으면 같은 이름의 환경변수)의 플랫폼별 키로 받는다 — `X_COOKIES_FILE` · `THREADS_COOKIES_FILE` · `FACEBOOK_PROFILE_DIR` · `FACEBOOK_COOKIES_FILE` · `INSTAGRAM_SESSION_FILE`(`--collector instaloader` 명시 선택 시에만 사용). 상대경로는 활성 `.env.local`이 있는 폴더 기준이며(미존재 시 `SIPHER_HOME` 또는 기존 파일이 있는 sipher 루트 기준), 파일은 git이 무시하는 `.sipher-auth/`에 둔다. 호출 인자(CLI 플래그·함수 인자)가 키보다 우선한다. Threads는 키가 없을 때 `SIPHER_HOME`이 설정되면 `$SIPHER_HOME/.sipher-auth/threads_cookies.json`을 쓰고, 둘 다 미설정이면 예전 위치 `adapters/threads/threads_cookies.json`이 이미 있을 때 그대로 쓰며 없으면 `~/.sipher/.sipher-auth/threads_cookies.json`을 쓴다. 동시 실행 잠금(`facebook-aside.lock`·`instagram-aside.lock`)과 상태 파일(`*-state.json`), 새 Instagram 계정 경고 잠금(`instagram-account-warning.lock`)은 `SIPHER_HOME/.sipher-auth/`(기본 `~/.sipher/.sipher-auth/`)를 공유하며, `SIPHER_HOME` 미설정 시 Instagram 계정 경고 잠금 검사는 홈과 현재 sipher 루트 양쪽을 모두 확인한다.
- **경계:** 어댑터는 수집·정규화만 담당하며, 라우팅·로컬 문서 변환·OCR·전사·Markdown 렌더링은 `core`가 담당한다.

## 라이선스 원칙

세 가지 소싱 방식이 있고, 각각 라이선스 의무가 다르다:

1. **Vendoring(소스 코드 복사)** — threads(MIT,
   [vdite/threads-scraper](https://github.com/vdite/threads-scraper)), web(MIT,
   [fivetaku/insane-search](https://github.com/fivetaku/insane-search)). 원본
   라이선스가 재배포 시 저작권 고지·permission
   notice 동봉을 요구하면(MIT류) `adapters/<name>/LICENSE`(전문)와
   `adapters/<name>/_SOURCE.md`(출처·커밋 SHA·이식일 스탬프)를 반드시 둔다.
2. **pip 라이브러리 직접 호출(import 또는 subprocess)** — youtube
   ([yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp), Unlicense/MIT), instagram
   ([instaloader/instaloader](https://github.com/instaloader/instaloader), MIT),
   tiktok·x([mikf/gallery-dl](https://github.com/mikf/gallery-dl), **GPL-2.0**).
   라이브러리 자체를 vendor하지 않으므로(사용자가 자기 pip 환경에 별도 설치)
   재배포 의무가 없다 — `requirements.txt`에 라이선스와 버전 핀만 명시하면
   충분하다. GPL 라이브러리라도 **subprocess(별도 프로세스) 호출은 동일
   프로세스 결합이 아니므로 GPL 전파 조건(파생 저작물)에 해당하지 않는다는
   것이 통설**이다(tiktok·x/gallery-dl 케이스).
   Python import로 직접 호출하는 경우(instagram/instaloader)는 MIT라 애초에
   전파 이슈가 없다.
3. **자체 작성(First-party, MIT)** — facebook, naver_blog. sipher 저장소와 동일한
   MIT 라이선스로 제공되는 자체 구현이며 별도 제3자 `_SOURCE.md`/`LICENSE`가
   필요하지 않다.

## 비목표 (어댑터 공통)

- 인물 단위 영구 아카이브 · 통합 갤러리 · 검색 UI · 임베딩 인덱싱
- 외부 노트/문서 자동 합성 (어댑터는 수집·정규화 JSON/Markdown 출력까지만 담당)
