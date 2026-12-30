<!-- 언어: 한국어 · [English](README.md) -->

# Sipher

**SNS 글부터 웹 페이지, 문서·이미지·음성·영상까지 — 흩어진 소스와 형식을 하나로 빨아들여, 정해진 Markdown(`.md`)과 JSON으로 내놓습니다.**

> **현재 공개 버전: v0.1.13**

Sipher는 **여러 SNS·웹의 글을 읽는 수집기**이자, **다양한 문서·이미지(OCR)·음성·영상을 같은 Markdown(`.md`)으로 바꾸는 통합 변환기**입니다. 입력이 URL이든 내 컴퓨터의 파일이든 명령 하나로 받아, 항상 같은 정규화 구조와 정직한 상태 라벨로 돌려줍니다.

- **축 1 · 여러 SNS와 웹의 글 읽기** — Threads·YouTube·Facebook·Instagram·TikTok·X·네이버 블로그와 일반 웹 페이지까지, 주소 하나만 주면 본문·작성자 후속글·인용·댓글·미디어·자막을 알맞은 추출기로 라우팅해 읽습니다.
- **축 2 · OCR과 여러 문서·미디어의 Markdown(`.md`) 변환** — PDF·DOCX·PPTX·XLS·XLSX·CSV·IPYNB·MSG·ZIP·TXT·MD 문서 변환, 이미지 속 글자 비전 OCR, 음성·영상 전사까지 모두 축 1과 **똑같은 스키마와 `.md` 출력**으로 합칩니다.

**AI 보강(비전 OCR·음성 전사)까지 전부 무료 티어 + 로컬 모델로 돌아갑니다 —
기본 설정 기준 API 비용 $0. 유료 API는 직접 켜야만 동작하는 옵트인입니다.**

> **Sipher** = *siphon*(빨아들이다) + *(de)cipher*(해독·정제하다).
> 어떤 주소든, 어떤 파일이든 빨아들여 한 가지 깨끗한 구조로 해독합니다.

```bash
# 축 1: SNS · 웹 URL 읽기
python -m core fetch "https://www.threads.net/@someone/post/XXXX" --out post.md

# 축 2: 로컬 문서 · 이미지(OCR) · 음성·영상을 같은 Markdown(.md)으로
python -m core fetch ./report.pdf --out report.md
python -m core fetch ./slide.png --out slide.md
python -m core fetch ./meeting.m4a --out meeting.md
```

```
→ 소스와 형식이 달라도 결과는 하나:
  사람이 읽는 Markdown(.md, 기본) 또는 구조화 JSON(--json)
```

> **v0.1.13에서 바뀐 점**
> - Claude Code · Codex · Antigravity 3벤더 공용 플러그인(훅 0건)과 `SIPHER_HOME`(기본 `~/.sipher`) 공유 설정·잠금·로그인 경로(Threads 기본 쿠키 홈 저장 포함)·공유 `.venv`·이관 안내를 추가했습니다.
> - Facebook 단일 방문 수집·전체 댓글/답글·동시 실행 잠금·`aside mcp` 릴스 분할 읽기 및 부분 묶음 댓글 수 재계산, Instagram HTTP 200 HTML 경고 감지 확대, Markdown 댓글 수 표기 및 일반 웹 「본문 껍데기만」 오표시를 고쳤습니다.
> - 전체 변경 내역: [CHANGELOG.md](CHANGELOG.md)

---

## 왜 Sipher인가

자료는 늘 흩어져 있습니다. YouTube는 `yt-dlp`, TikTok은 `gallery-dl`, Threads는 헤드리스 브라우저, 네이버 블로그는 모바일 API가 필요하고, PDF·PPTX·스크린샷·녹음 파일은 또 제각각 다른 변환기와 OCR 도구를 거쳐야 합니다.

Sipher는 **하나의 진입점과 하나의 출력 형식**으로 이 번거로움을 없앱니다:

- **하나의 명령, 두 축의 입력.** 7개 SNS/블로그 + 범용 웹 폴백 + 로컬 파일(문서·텍스트·이미지·음성·영상 26개 확장자)이 전부 *같은* 정규화 구조와 Markdown(`.md`)으로 나옵니다.
- **결정적 파싱 우선, AI도 기본값 $0.** 타이핑된 글과 문서는 LLM 없이 바로 추출하고(무료), 이미지 속 글자는 무료 비전 OCR 앙상블, 음성·영상은 로컬 전사 → 무료 Groq 폴백으로 처리합니다.
- **정직한 라벨.** 모든 결과의 `meta`에 실제로 무슨 일이 있었는지 라벨이 붙습니다(`--json`으로 확인, Markdown에는 실패·건너뜀을 꼬리말에 표기) — `done`·`partial`·`fetch_failed`·`skipped_no_tool`·`skipped_no_provider`·`not_requested`. 조용한 실패도, 건너뛴 단계를 "성공"이라 속이는 일도 없습니다.
- **얇은 라우터, 재구현 아님.** 검증된 오픈소스 도구와 자체 어댑터를 하나의 규격으로 묶을 뿐, 바퀴를 다시 만들지 않습니다.

---

## 1. 여러 SNS와 웹의 글을 읽습니다

주소(URL)만 넘기면 호스트를 코드로 판별해 알맞은 어댑터로 보냅니다. 7개 주요 플랫폼에 걸리지 않는 `http(s)` 주소는 범용 웹 아티클 폴백이 처리합니다.

| 소스 | 얻는 것 |
|---|---|
| **Threads** | 본문·원글 작성자 후속글·접힌 rich-text 카드를 기본 수집. 원글 작성자 후속글은 출처 시각이 있을 때 작성자의 실제 게시 시간순으로 반환. continuation은 stderr progress를 내며 45초 예산 뒤에도 확보분을 정직한 `partial` 결과로 반환. 한 번에 이어 읽는 페이지는 최대 8쪽. 타인 댓글은 `--all-comments`(후속글을 더 찾아가는 단계는 생략), 조건부 deep 크롤은 `--auto`, reply tree까지 따라가는 크롤은 `--deep`(기본 최대 100쪽, `--max-pages`로 조절)으로 명시. |
| **YouTube** | 설명·챕터·메타·영상·자막 파일, `--from-start`(라이브 처음부터). 한국어·영어 자막이 있으면 글로도 가져옵니다(언어는 `--sub-langs`로 바꾸고, `--no-transcribe`로 끔). 인기순 첫 댓글은 `youtube-comment-downloader`가 있으면 함께 가져오고, 모든 화질을 고르려면 Deno와 `ffmpeg`가 필요합니다([따로 설치할 것](#따로-설치할-것)). 라이브 채팅 replay는 전용 명령으로 받습니다: `python -m adapters.youtube.cli fetch <URL> --with-chat --media-dir DIR`. |
| **Facebook** | 본문, **풀사이즈 사진**(글에 보이는 사진마다 사진 보기 페이지를 열어 큰 파일로), 영상, **일반 글 댓글·답글 및 릴스 댓글 패널**(`--smart` 기본 ON·`--limit` 미지정 시 `모든 댓글` 정렬 전환, `댓글 더 보기`, 접힌 답글을 더 나올 것이 없을 때까지 수집; `--limit N` 지정 시 그 수만큼 수집하며, 릴스에서는 최상위 댓글 기준이라 화면에 이미 펼쳐진 답글까지 건너뛰고 접힌 답글도 펼치지 않음, `meta.comments_label`·`meta.comment_collection_mode`로 결과 표시). `+N` 뒤에 접힌 사진은 `--deep`을 주면 사진 묶음 페이지까지 찾아가며, 이때 글 밖의 앨범 사진이 섞일 수 있습니다. 게시물(`/posts/`·`permalink.php`), 그룹 글(`/groups/<그룹>/permalink/<번호>`), 사진, 영상(`/videos/`·`/watch`), 릴스(`/reel/<번호>`), 공유 링크(`/share/…`)를 받습니다. 단일 페이지 방문으로 이미지·영상·댓글을 보강하며 로그인·보안 확인(캡차)·계정 경고·일시 차단 화면이 감지되면 즉시 중단하고, 동시 실행 잠금(`facebook-aside.lock`)을 기본 경로와 `--collector aside`가 공유해 한 번에 1건씩만 엽니다. `meta.post_kind`(`reel`·`video`·`post`, 리다이렉트된 최종 주소가 릴스·영상이면 그것을 우선 쓰고 아니면 입력 주소로 정함)와 `meta.post_video_count`(게시물 자체에 든 영상 수, 모르면 `null`)로 사진 글과 영상 글을 가릅니다 — `meta.video_count`는 여전히 추천 영상까지 포함해 페이지가 불러온 영상을 모두 셉니다. 릴스는 영상 트랙(페이지가 불러온 트랙 가운데 가장 높은 화질)과 음성 트랙을 따로 받습니다. **골라 쓰는 길(`--collector aside`)**: 지정할 때만 Facebook에 로그인된 Aside 브라우저로 글·릴스·영상·사진 주소 1건을 쿠키 파일 없이 읽습니다(프로필·타임라인 불가). 원본 크기 사진(`+N` 뒤에 접힌 사진 포함)과 영상을 받습니다. 일반 글·영상·사진은 초기 페이지 데이터에 이미 담긴 첫 댓글만 읽고, 릴스(`/reel/<번호>`·`/reels/<번호>`)는 `aside mcp` 단일 세션·단일 탭에서 지연 렌더링되는 댓글 패널을 최대 15초 기다려 열어 정렬 전환·`댓글 더 보기`(회당 15초 대기·스피너 유예·단추 잔류 시 1회 재시도)를 16KiB 묶음 전송으로 나눠 읽습니다. 접힌 답글은 `--limit` 미지정일 때만 펼치며, 유한 `--limit`을 주면 최상위 댓글에만 한도를 적용하고 답글(화면에 이미 펼쳐진 답글 포함)은 건너뛰며 접힌 답글도 펼치지 않습니다(`meta.comment_collection_mode: "reel_panel"`, `meta.comments_label`: 전부 `collected`, 더 보기·미펼침 답글·패널 수 부족·성장 정지 `stopped_no_growth`·중간 끊김·`--limit` 시 `partial`, 댓글 없음 확인 시 `none`, 패널 미준비·실패 시 `fetch_failed`). 중간 묶음 실패 시에도 이미 받은 댓글을 `partial`로 보존하며, 이때 `top_level_count`·`expanded_reply_count`는 실제 수신 목록으로 다시 세고 DOM 전용인 `collapsed_reply_threads`는 `null`로 남깁니다. 동시 1건, 글 사이 최소 60초, 시간당 최대 10건을 자동 적용하고 글마다 20~40초(댓글 읽는 시간 포함, 중복 합산 안 함; 사진 보기는 장당 6~12초) 머물며, 로그인·경고·차단 화면이 보이면 즉시 멈춥니다. `aside` CLI가 필요합니다([따로 설치할 것](#따로-설치할-것)). |
| **Instagram** | 캡션·첫 댓글·원본 사진/릴스·메타. **기본 경로(`--collector aside`)**: 로그인된 Aside 브라우저로 읽기 전용 수집 + 쿠키 없는 원본 미디어 1회 내려받기(분리된 영상·음성은 `ffmpeg` 무손실 결합). `https://`로 시작하는 단일 게시물(`/p/`)·릴스(`/reel/`·`/reels/`) URL 1건만 허용하며 어댑터 자체 3종 제한(동시 1건 잠금·게시물 간 최소 15초·시간당 최대 10건, 초과 시 대기열·쿠키 전환 없이 재시도 시각 안내)을 적용하고 첫 경고·로그인·차단 시 즉시 중단합니다. `aside` CLI(`SIPHER_ASIDE_EXE` 환경변수 설정 시 그 경로, 미설정 시 `PATH` 또는 `~/.aside/cli/aside.exe`)와 Instagram 로그인이 필요합니다([따로 설치할 것](#따로-설치할-것)). **명시 쿠키 경로(`--collector instaloader`)**: `aside`가 미설치·미로그인된 환경에서는 `--collector instaloader`를 직접 지정하세요(직접 지정할 때만 동작, 자동 폴백 없음). **계정 잠김 위험 경고**: 쿠키·세션 기반 요청을 Instagram이 자동화 활동으로 탐지해 계정 경고나 로그인 차단, 잠금으로 이어질 수 있습니다([Instaloader Troubleshooting](https://github.com/instaloader/instaloader/blob/master/docs/troubleshooting.rst)의 429 임시 차단·체크포인트 안내 참조). 계정 경고(`feedback_required`·spam·429·checkpoint·로그인 강제) 시 `.sipher-auth/instagram-account-warning.lock`을 남기고 파일을 지울 때까지 세션 요청을 차단합니다. |
| **TikTok** | 캡션·통계·메타와 영상, 사진 글이면 사진 전부와 소리. 게시물 주소와 공유용 단축 링크(`vm.tiktok.com`·`vt.tiktok.com`·`tiktok.com/t/…`)를 모두 받습니다. 댓글은 받지 않습니다. `--collector aside`는 Aside 브라우저로 캡션과 화면에 보이는 댓글(최대 20개)을 읽기만 하는 옵트인 수집입니다(미디어는 받지 않고, 단축 링크가 아닌 게시물 주소가 필요함). `aside` CLI(`SIPHER_ASIDE_EXE` 환경변수 설정 시 그 경로, 미설정 시 `PATH` 또는 `~/.aside/cli/aside.exe`)와 TikTok에 로그인된 브라우저가 필요합니다([따로 설치할 것](#따로-설치할-것)). 로그인·캡차·계정 경고 화면이 나오면 멈춥니다. |
| **X** | 원글 본문, 작성자가 이어 쓴 글(`author_thread[]`), 인용한 포스트(`quoted[]` — 인용 아티클은 제목·표지·이미지까지), 저자 대댓글과 타인 답글(`comments[]`, 항목마다 `kind` 표시), 원본 해상도 사진·영상. 게시 시각은 `created_at_utc`(ISO 8601 UTC, 모르면 `null`)로 싣고, `media_files[]` 항목마다 `origin`(`self`·`quoted:<id>`·`comment:<id>`)을 붙여 인용 글이나 답글의 이미지를 원글 것으로 읽지 않게 합니다. **X 로그인 쿠키 필수**(`X_COOKIES_FILE`, 아래 "로그인 파일" 참조) — 없으면 빈 성공이 아니라 `AuthRequired` 오류로 알립니다. `--max-replies N`(기본 100)은 타인 답글에만 상한을 겁니다. |
| **네이버 블로그** | 글 한 건의 본문·메타와, 네이버가 내주는 가장 큰 크기의 이미지(본문 사진은 가로 966px까지, 첨부·배너는 원본). 댓글은 받지 않습니다. 블로그 전체는 `python -m adapters.naver_blog.cli scrape <블로그 ID>`로 받습니다. (표준 라이브러리만 사용 — 외부 의존 없음, 다운로드는 `core.media_io` 사용.) |
| **일반 웹 아티클** | 7개 플랫폼에 안 걸리는 모든 `http(s)` 주소의 범용 폴백. 2-tier: 빠른 정적 fetch → SSR 껍데기면 JS 렌더(Google Chrome 필요, [따로 설치할 것](#따로-설치할-것)). 다음 페이지가 이어지는 글·목록은 같은 사이트 안에서 최대 3쪽까지 따라갑니다(`--max-pages` 1~10, `pages[]`·`items[]` 반환). SSRF 방어 내장. `nav`·`header`·`footer`·`aside` 태그로 표시된 메뉴·바닥글은 본문에서 뺍니다(`nav`는 어디서나, 나머지 셋은 `main`·`article` 밖일 때). 수집에 실패하면(확인 화면·오류 상태) 저장하지 않고 종료 코드 1로 끝냅니다. |

### SNS 수집 세부 동작

#### 이미지가 주인 게시물: 배경음은 전사하지 않는다

Instagram·Facebook·TikTok의 사진 게시물·카드뉴스·carousel에는 배경음이 깔려 있는 경우가 많습니다. sipher는 이 배경음을 전사하지 않습니다. `transcript`는 `null`로 남고, `meta.transcript_label`은 `skipped_ambient_audio`이며, 오디오 파일 경로는 `meta.ambient_audio_paths`에 따로 담깁니다. 이 세 플랫폼 결과에는 `meta.content_primary`(`visual`·`mixed`·`spoken`, 미디어 개수를 모르면 `null`)도 붙고, `visual`일 때만 전사를 건너뜁니다.

#### Threads 진행 상태 · 게시 시각 · 후속글 순서 · 제한된 글

- **진행 상태와 `partial` 결과**: Threads 진행 event는 **stderr** JSON Lines로 나오고 stdout에는 최종 Markdown 또는 JSON만 나옵니다. `meta.author_thread.resolution.status == "partial"`은 수집 실패가 아닙니다. root와 확보된 원글 작성자 후속글은 유효하며, continuation 시간 예산 안에 해소되지 않은 범위는 `partial_reason`과 `unresolved_candidates`로 확인합니다. `--deep` 크롤이 도는 동안에는 stderr에 JSON Lines와 함께 사람이 읽는 진행 막대도 나옵니다. Python 호출자는 `core.fetch()` 또는 `adapters.threads.fetch()`에 `progress=callback`을 넘겨 같은 lifecycle event dict를 직접 받을 수 있습니다.
- **게시 시각**: 각 게시물의 원래 게시 시각을 `created_at_utc`(ISO 8601 UTC, 예: `2025-08-28T03:12:45+00:00`)로 담습니다. 위치는 root `meta`, 모든 `author_thread[]` 항목, 모든 댓글입니다. 출처에 시각이 없으면 `null`이며, sipher가 페이지를 수집한 시각인 `fetched_at`으로 대신 채우지 않습니다.
- **원글 작성자 후속글 순서**: `author_thread[]`는 GraphQL·continuation 요청에서 글을 발견한 순서가 아니라 원글 작성자의 게시 시각순으로 반환됩니다. 두 글의 출처 시각이 같거나 시각을 알 수 없으면 기존 발견 순서를 유지합니다. 전체 중첩 reply tree를 재구성하지 않으며, `comments[]`에는 정렬을 적용하지 않습니다.
- **제한된 Threads 글**: 로그인하지 않은 브라우저에 「This content isn't available to everyone」 화면이 뜨면 기본 수집과 `--auto`에서 이를 알아보고 `root_not_found: content_restricted`로 멈춥니다(진행 이벤트 `collection_failed`, `reason: content_restricted`). 쿠키 파일(`THREADS_COOKIES_FILE`, `python -m adapters.threads.threads_scraper_v2 --login`으로 생성 — 아래 「로그인 파일」 참조)을 설정한 뒤 다시 받아 보세요. 지역이나 공개 대상 제한일 수도 있어서 로그인으로 반드시 열린다는 보장은 없습니다.

#### 수집 일부가 실패할 때

한 단계가 실패해도 이미 모은 데이터는 버리지 않습니다.

- **YouTube** — 미디어 폴더를 만들지 못해도 제목·설명·챕터는 그대로 돌려주고, `meta.video_label`(채팅을 요청했다면 `meta.chat_label`도)이 `download_failed`가 됩니다.
- **TikTok** — gallery-dl이 메타를 비워 돌려주면, 오류는 원래 문장을 그대로 두고 gallery-dl이 남긴 원인을 덧붙입니다: `: <kind> — <설명> (gallery-dl: <근거 줄>)`. `kind`는 `content_restricted`(로그인 필요 또는 공개 범위 제한), `region_locked`, `not_found`(없거나 삭제됨), `rate_limited`(요청 한도에 걸림, HTTP 429 — 잠시 뒤 다시 시도), `blocked`(접근이 차단됨, HTTP 403 — 잠시 뒤 다시 시도), `challenge`(TikTok 봇 확인을 넘지 못함 — 일시적일 수 있어 다시 시도할 만함), `unknown`(gallery-dl이 알려진 원인을 남기지 않음) 중 하나입니다.

---

## 2. OCR과 여러 문서·미디어도 함께 Markdown(`.md`)으로 만듭니다

URL 자리에 **내 컴퓨터의 파일 경로**를 그대로 넘기면 됩니다. sipher는 로컬 파일을 먼저 확인해 `platform: "local"`로 분류하고, 문서 변환·비전 OCR·음성 전사를 거쳐 **축 1(SNS·웹)과 완전히 같은 정규화 구조와 Markdown(`.md`)**으로 내놓습니다. 이미지 OCR과 음성·영상 전사는 SNS에서 내려받은 미디어에도 똑같은 파이프라인으로 동작합니다.

### 지원하는 로컬 파일 형식 (26개 확장자)

| 분류 (`meta.file_type`) | 지원 확장자 | 처리 방식 | 기본 실행(`--smart` ON) 동작 |
|---|---|---|---|
| **문서** (`document`, 9종) | `.pdf` · `.docx` · `.pptx` · `.xls` · `.xlsx` · `.csv` · `.ipynb` · `.msg` · `.zip` | **MarkItDown** 결정적 변환(LLM 호출 0회)으로 `body_text` 생성. `.ipynb`는 노트북 셀을, `.msg`는 Outlook 메일 헤더·본문을, `.zip`은 압축 안의 파일을 재귀 변환해 하나의 Markdown으로 합칩니다 | 자동 변환. `meta.conversion: "markitdown"`, `meta.conversion_label`(`done`·`failed`·`skipped_no_tool`) 기록 |
| **텍스트** (`text`, 2종) | `.txt` · `.md` | UTF-8로 바로 읽어 `body_text`에 적재 | 자동 읽기 |
| **이미지** (`image`, 6종) | `.jpg` · `.jpeg` · `.png` · `.webp` · `.gif` · `.bmp` | **무료 비전 OCR 앙상블**(writer→judge 교정)으로 이미지 속 글자를 읽어 `ocr_text[]`에 적재 | 자동 OCR 시도(키·로스터 없으면 `meta.ocr_label: "skipped_no_provider"`). `--no-smart` 또는 `--no-ocr`로 끄면 `not_requested` |
| **음성** (`audio`, 5종) | `.mp3` · `.m4a` · `.wav` · `.aac` · `.ogg` | **로컬 전사 우선 → 무료 Groq 폴백**으로 `transcript` 생성 | 자동 전사(`--no-smart`에서도 유지, 끄려면 `--no-transcribe`) |
| **영상** (`video`, 4종) | `.mp4` · `.mov` · `.mkv` · `.webm` | 오디오 트랙 확인 후 **로컬 전사 우선 → 무료 Groq 폴백**으로 `transcript` 생성(`ffmpeg` 필요) | 자동 전사(`--no-smart`에서도 유지, 끄려면 `--no-transcribe`) |

- **미지원 입력**: 위 목록 밖 확장자(예: `.epub` — MarkItDown 0.0.2에 epub 컨버터 없음)와 디렉토리 경로는 정직하게 오류(`ValueError`)로 거부합니다.
- **문서 안의 그림·스캔 PDF**: MarkItDown은 문서 안의 텍스트 구조를 변환하며, 문서 내부 이미지나 텍스트 레이어 없는 스캔 PDF에는 OCR을 걸지 않습니다. 스캔 페이지나 슬라이드 이미지는 이미지 파일(`.png`/`.jpg` 등)로 내보내 넣으면 비전 OCR이 동작합니다.
- **MarkItDown 미설치·로딩 불가 시**: 강제로 멈추지 않고 `body_text: null`, `meta.conversion_label: "skipped_no_tool"`로 정직하게 저하(degrade)합니다. 변환 중 파서 오류가 나면 `failed`와 `meta.conversion_error`를 남깁니다.

```bash
# 문서·노트북·압축 파일을 Markdown(.md)으로 저장
python -m core fetch ./proposal.pdf --out proposal.md
python -m core fetch ./slides.pptx --out slides.md
python -m core fetch ./analysis.ipynb --out analysis.md
python -m core fetch ./bundle.zip --out bundle.md

# 스크린샷·스캔 이미지에서 글자 뽑기 (기본 --smart ON으로 OCR 자동 시도)
python -m core fetch ./receipt.png --out receipt.md

# OCR을 끄고 메타만 확인 / --no-smart 상태에서 OCR만 명시 실행
python -m core fetch ./receipt.png --no-ocr --json
python -m core fetch ./receipt.png --no-smart --ocr --out receipt.md

# 녹음·영상 파일 전사를 Markdown(.md)으로 저장
python -m core fetch ./interview.mp4 --out interview.md
```

### 스마트 자동 추출(기본 ON)과 보강 제어

- `--smart`(기본 ON) / `--no-smart` — 기본 실행만으로 미디어 다운로드·OCR·전사·첫 댓글(지원 플랫폼)을 자동 시도합니다. 자동 보강을 끄고 `--download`·`--ocr`·`--transcribe`로 골라 켜려면 `--no-smart`를 씁니다.
  - **로컬 이미지 파일**: 기본 실행(`--smart` ON)에서 OCR을 자동 시도합니다. `--no-smart`나 `--no-ocr`을 주면 시도하지 않고 `meta.ocr_label: "not_requested"`가 되며, `--no-smart --ocr`로 다시 켤 수 있습니다.
  - **로컬 음성·영상 파일**: `--no-smart`에서도 전사를 유지하므로, 끄려면 `--no-transcribe`를 주세요.
- `--ocr` / `--no-ocr` — 이미지 속 텍스트 추출 강제 켜기/끄기. 설정된 writer 하나가 후보를 만들고 설정된 judge가 이미지와 대조해 교정합니다(NIM 키가 없으면 judge 로스터에 적은 Google 항목을 씁니다) — 로스터 구성은 아래 「무료 AI 스택」 참조.
- `--transcribe` / `--no-transcribe` — 음성/영상 전사 강제 켜기/끄기. 로컬 전사 우선, 없거나 실패하면 **무료 Groq 전사로 자동 폴백** — GPU 없는 머신도 Groq 키와 `ffmpeg`만으로 전사할 수 있습니다. 이때 오디오가 Groq로 전송됩니다.

### OCR 실패 기록과 시간 제한: `meta.ocr_errors`

OCR이 실패한 이미지가 있으면 `meta.ocr_errors`에 실패한 이미지마다 `media_path`, 원인 `reason`, 그리고 `attempts`가 담깁니다. `attempts`는 실패한 프로바이더 호출마다 `{provider, reason}` 한 건씩이며, writer와 judge(시도했다면 유료 폴백 포함)가 모두 들어갑니다. 실패한 이미지가 없으면 이 키는 없습니다. `reason`은 `timeout`·`http_5xx`·`http_4xx`·`bad_json`·`bad_response`·`network`·`rate_limited`·`quota_exhausted`·`empty_response`·`writer_failed`·`judge_failed`·`file_missing`·`deadline`·`unexpected`·`other` 중 하나입니다. `meta.ocr_label`은 받은 이미지가 전부 성공했을 때만 `done`입니다 — 어댑터가 신고한 이미지 수가 실제로 받은 수보다 적어도 같습니다.

느린 provider 하나가 작업을 붙잡지 못하게 하는 규칙이 셋 있습니다.

- **연달은 시간 초과** — 같은 provider·모델이 한 항목에서 연달아 2번 시간 초과하면, 나머지 이미지에서는 건너뜁니다. 실패한 이미지의 `attempts`에는 `reason: "timeout_skipped"`로 나타납니다. 다음 항목은 처음부터 다시 시작합니다.
- **게시물 마감** — `OCR_POST_DEADLINE`(기본 900초, `0`이면 마감 없음)이 한 항목의 OCR 시간을 제한합니다. 마감이 지나면 provider를 더 부르지 않고, 이미 진행 중인 호출은 끝나기를 기다립니다. 마감에 걸린 이미지는 `reason: "deadline"`으로 기록되고, `meta.ocr_label`은 `partial` 또는 `failed`가 됩니다.
- **대기 예산과 유료 폴백 동의** — rate-limit 쿨다운 대기 시간은 **항목 하나당** `OCR_MAX_TOTAL_WAIT`(기본 600초)까지입니다. 설정된 무료 writer가 모두 소진되면 대화형 터미널에서 유료 폴백을 쓸지 `[y/N/always]`로 한 번 묻습니다(`y`는 이번 실행만, `always`는 `.env.local`에 저장, 60초 무응답 시 "아니오", 같은 프로세스에서 재질문 없음).

### 전사 결과: 라벨·오류·품질

`meta.transcript_label`은 오디오가 어떻게 됐는지 알려 주므로, 전사가 비어 있어도 이유가 모호하지 않습니다. `done`·`partial`·`failed`와 건너뜀 라벨 외에 다음 값이 있습니다.

- `none` — 전사할 음성·영상이 없습니다.
- `not_downloaded` — 게시물에 영상이 있지만 파일을 받지 못했습니다.
- `no_audio` — 받은 영상 전부에 오디오 트랙이 없습니다. 전사기를 부르지 않고, 해당 파일 경로는 `meta.no_audio_paths`에 담깁니다. 일부 영상만 소리가 없으면 그 파일은 개수에서 빼고 나머지로 라벨을 정합니다.
- `no_speech` — 오디오 트랙이 있고 전사도 성공했지만 남은 말이 없습니다. `transcript`는 `null`이 아니라 `""`입니다.
- `not_requested` — 그 단계를 껐습니다(`--no-transcribe`, 파이썬에서는 `transcribe=False`). 시도하지 않았다는 뜻이고, `meta.ocr_label`도 같은 방식으로 `not_requested`를 씁니다(`--no-ocr`, 또는 로컬 이미지에서 `--no-smart`). 어댑터가 그 키에 이미 남긴 라벨(예: YouTube)은 덮지 않습니다.

파일 전사가 실패하면 `meta.transcript_errors`에 담깁니다. 항목마다 `media_path`, 원인 `reason`, 그리고 `attempts`가 있고, `attempts`는 시도한 백엔드마다 `{backend, reason}` 한 건씩(`local` 다음 `groq`)입니다. 실패가 없으면 이 키는 없습니다. `reason`은 `no_audio_stream`·`app_blocked`·`decode_failed`·`timeout`·`upload_unavailable`·`rate_limited`·`auth`·`network`·`http_5xx`·`bad_response`·`missing_file`·`unexpected`·`other` 중 하나입니다.

`meta.transcript_quality`에는 전사에 성공한 파일마다 항목이 하나 있습니다: `media_path`, `backend`, `no_speech`, `dropped`(뺀 구간 수), `segments`. Groq가 구간별 신호(`no_speech_prob`·`avg_logprob`·`compression_ratio`)를 돌려주면, 신호가 말 없음으로 가리킨 구간은 전사 글에서 빠지고 `segments`에 `dropped: true`와 그 구간의 글로 남아 필요하면 되살릴 수 있습니다. 말 없는 구간에 자주 잘못 찍히는 문구(「감사합니다」·「다음 영상에서 만나요」)도 신호가 뒷받침할 때 같은 방식으로 빼고 `drop_reason: "hallucination_phrase"`를 붙입니다. 응답에 쓸 만한 신호가 없으면 아무것도 빼지 않고 `segments`는 `null`입니다. 로컬 백엔드에는 구간별 신호가 없습니다. 대신 `.srt`가 있으면 묶음 반복(같은 글이 3구간 이상, 구간 평균 0.2초 미만 — 첫 구간만 남김)만 빼고, `segments`에 모든 구간을 싣습니다. 뺀 구간에는 `drop_reason: "repeat_burst"`가 붙습니다. `.srt`가 없거나 모양이 어긋나면 아무것도 빼지 않고 `segments`는 `null`입니다. 글이 빈 채로 돌아온 파일은 `no_speech`로 셉니다.

---

## 무료 AI 스택 — 기본값 기준 $0

Sipher의 AI 보강은 **유료 키 없이 끝까지 돌아가도록** 설계됐습니다. 신뢰성은 결제를 늘리는 대신 **무료 provider를 여러 개 겹쳐서**(멀티-provider 사다리) 얻습니다.

| 단계 | 동작 방식 | 비용 |
|---|---|---|
| 본문·댓글·로컬 문서 | 결정적 파싱(MarkItDown·어댑터 파서) — LLM 안 씀 | 무료 |
| 이미지 OCR | `.env.local`의 **writer/judge 로스터**(`OCR_CANDIDATES`/`OCR_JUDGES`, `provider:model` 목록 — 코드에 내장된 로스터는 없음). 살아 있는 첫 writer가 후보 하나를 만들고, 살아 있는 첫 judge가 이미지를 직접 보며 그 후보를 교정 — 검증 안 된 결과 없음, 다수결 없음. provider는 `google`(Google AI Studio)과 `nim`(NVIDIA NIM) 두 가지이며, API 키와 두 목록을 모두 채워야 OCR이 돌아갑니다(`.env.example` 참조) | 무료 티어 |
| 음성/영상 전사 | **로컬 우선**: 로컬 음성 전사 도구([따로 설치할 것](#따로-설치할-것)) → **무료 폴백**: Groq 무료 전사(한도 시 무료 버킷 자동 전환). 영상은 `ffmpeg`로 오디오만 추출해 업로드하므로 `ffmpeg`가 필요하고, 추출한 오디오가 25MB 이하여야 합니다 | 로컬 / 무료 티어 |
| 유료 폴백 | 설정된 무료 writer가 전부 소진된 뒤에만 고려됨. `OCR_PAID_FALLBACK`·`ANTHROPIC_API_KEY`와 모델 환경변수(필수, 내장 기본값 없음, `.env.example` 참조)를 직접 설정해야 켜짐. 결과도 `OCR_JUDGES`를 거침 | 옵트인 |

- 무료 한도가 소진되면 조용히 과금되는 대신 **정직한 skip/degrade 라벨**을 남깁니다.
- NVIDIA NIM 키는 [build.nvidia.com](https://build.nvidia.com)에서 카드 등록 없이 무료 발급할 수 있습니다.

---

## 출력 구조

소스가 SNS든, 일반 웹이든, 로컬 문서·이미지·음성·영상이든 **정규화 스키마는 하나**입니다:

```json
{
  "source": "...",
  "platform": "threads | youtube | facebook | instagram | tiktok | naver_blog | x | web | local",
  "body_text": "...",
  "comments": [ { "author": "...", "text": "...", "likes": 0 } ],
  "ocr_text": [ { "media_path": "...", "text": "..." } ],
  "transcript": "... 또는 null",
  "media_paths": [ "media/..." ],
  "meta": { "...": "정직 라벨 + 플랫폼/파일 메타데이터" }
}
```

일부 플랫폼은 이 구조에 키를 더합니다. Threads와 X는 작성자가 이어 쓴 글 `author_thread[]`를, X는 인용한 포스트 `quoted[]`도 돌려줍니다. 일반 웹은 페이지별 본문 `pages[]`와 목록에서 뽑은 항목 `items[]`를 더합니다. 댓글의 좋아요 수는 YouTube에서 `votes`, Instagram 기본 경로에서 `likes_count`에 들어갑니다. X의 `meta.media_files`에는 받은 파일과, 확인 가능한 경우 실측 `width`/`height`가 담깁니다. 로컬 파일(`platform: "local"`)은 `meta.file_type`·`meta.size_bytes`와(문서일 때) `meta.conversion`·`meta.conversion_label`을 싣습니다.

기본 출력은 사람이 읽는 **Markdown(stdout)**, 기계용 구조는 `--json`, 파일 저장은 `--out FILE`입니다(`--out`으로 Markdown을 저장하면 미디어 경로가 출력 파일 기준 상대경로로 정리됩니다).
Markdown에는 본문(문서 변환 결과·웹의 2쪽 이후 포함)·작성자 후속글(`author_thread[]`)·인용 포스트(`quoted[]`)·목록 항목(`items[]`)·댓글·미디어 경로·OCR 글·전사가 들어가고, 실패하거나 건너뛴 단계는 꼬리말에 적힙니다. `meta` 라벨을 포함한 전체 구조는 `--json`으로 봅니다.

---

## 무엇 위에 서 있나 — 소스와 크레딧

"검증된 도구를 묶는다"의 실체입니다. 소스·형식별로 어떤 코드를 쓰는지, 무엇이 저자가 직접 만든 것이고 무엇이 오픈소스인지 그대로 밝힙니다:

| 영역 | 기반 | 자체 제작 / 수정 |
|---|---|---|
| **Threads** | [vdite/threads-scraper](https://github.com/vdite/threads-scraper) (MIT) fork | [우리 fork](https://github.com/stepbyjason-lab/threads-scraper)에서 3건 수정: 미디어 추출·다운로드, 대상 스레드 스코핑(추천 피드 오염 제거), fast/deep 티어 디스패처. sipher는 rich-text·원글 작성자 continuation·progress·정직한 partial 결과를 더하며, 전체 토론 수집은 명시 opt-in. |
| **YouTube** | [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense) | 얇은 래퍼 — `--from-start`·라이브 채팅 replay 결선과 정규화만 자체 |
| **Facebook** | **저자가 직접 제작** | 풀사이즈 사진 회수, `--deep` 사진 묶음 확장, 릴스 영상·음성, 일반 글·릴스 댓글/답글 수집(`--limit` 선택), 단일 방문·동시 실행 직렬화, `--collector aside` 선택 경로(`aside mcp` 릴스 댓글 분할 읽기) |
| **Instagram** | Aside 브라우저 CLI(기본, 읽기 전용) / [instaloader](https://github.com/instaloader/instaloader) (MIT, `--collector instaloader` 명시 선택) | 읽기 전용 Aside 수집 + 무쿠키 원본 미디어 1회 내려받기(`ffmpeg` 무손실 DASH 결합) + 자체 3종 제한·즉시 중단; 명시 `instaloader` 쿠키 경로 + 정직한 access 라벨·경고 잠금 계층은 자체 |
| **TikTok** | [gallery-dl](https://github.com/mikf/gallery-dl) (GPL-2.0) | subprocess 경계로 호출(코드 비결합), `--collector aside` 선택 경로는 자체 |
| **X** | [gallery-dl](https://github.com/mikf/gallery-dl) (GPL-2.0) | TikTok과 같은 subprocess 경계 호출. 대화를 본문·저자 이어쓰기·인용 포스트·답글로 가르는 로직, 답글 상한, 쿠키 오류 처리는 자체 |
| **네이버 블로그** | **저자가 직접 제작** | 표준 라이브러리만 사용(외부 의존 없음, 다운로드는 공용 `core.media_io`) — 모바일 API + 네이버가 내주는 가장 큰 크기의 이미지 |
| **일반 웹** | [fivetaku/insane-search](https://github.com/fivetaku/insane-search) engine (MIT, vendored) | Tier1(WAF 그리드·SSRF 방어)은 engine을 쓰고 출력 인코딩, yt-dlp 호출, 확인 화면 판정(`validators.py`)을 수정. Tier2 JS-render·자동 승격·여러 페이지 수집은 자체 |
| **로컬 문서 변환** | [microsoft/markitdown](https://github.com/microsoft/markitdown) (MIT, pip) | 지연 임포트 래퍼 + 9종 문서 확장자 라우팅 + 정직한 `conversion_label` 저하 처리만 자체 |
| **비전 OCR · 전사 정규화** | **저자가 직접 제작** | 무료 writer→judge OCR 앙상블·시간/재시도 제어, 로컬→Groq 전사 사다리·품질 필터·정직 라벨, 통합 Markdown 렌더러 |

vendored 코드는 어댑터 폴더의 `_SOURCE.md`(출처·커밋 SHA·수정 내역)와 `LICENSE`(원본 전문)로 추적됩니다 — 상세는 [adapters/README.md](adapters/README.md).

---

## 빠른 시작

Python 3.10 이상이 필요합니다.

```bash
git clone https://github.com/stepbyjason-lab/sipher.git sipher
cd sipher

# LITE(기본) 또는 FULL 프로필 — venv 생성 + 의존성 설치
bash scripts/setup.sh lite       # bash (Windows는 Git Bash)
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Profile lite  # Windows PowerShell

# 실행 (URL 또는 로컬 파일 경로)
.venv/bin/python -m core fetch "<URL 또는 파일 경로>"
# Windows: .venv\Scripts\python.exe -m core fetch "<URL 또는 파일 경로>"
```

**프로필**

| 프로필 | 포함 범위 | 대상 |
|---|---|---|
| **LITE** | core(로컬 문서·OCR·전사·Markdown 렌더) + 네이버블로그 + YouTube + TikTok + 일반 웹 | 로컬 문서·이미지·음성 변환 + 공개 SNS/웹 + 무료 OCR(Google·NIM 키) + 무료 전사(Groq 키, GPU 없이). 개인 로그인 세션 불필요 — 공유 쉬움. |
| **FULL** | LITE + Threads + Facebook + Instagram + X | 브라우저 로그인 세션 필요(X는 로그인 쿠키, Instagram은 기본 `aside` CLI 로그인 또는 명시 `--collector instaloader` 세션). 개인용. |

Python 의존성은 [requirements-lite.txt](requirements-lite.txt)와 [requirements-full.txt](requirements-full.txt)에 있고, 설치 스크립트가 함께 설치합니다.
API 키(OCR 제공자, 전사용 `GROQ_API_KEY` 등) 설정은 [.env.example](.env.example)을 참고하세요.

### 따로 설치할 것

설치 스크립트가 넣지 않는 것만 모았습니다. 쓰려는 기능에 필요한 것만 설치하면 됩니다. venv를 활성화할 필요는 없습니다.

**어느 python을 쓰나:** 플러그인 사용자는 `~/.sipher/.venv`(또는 `$SIPHER_HOME/.venv`), 저장소 클론 사용자는 `<저장소>/.venv`의 python을 사용합니다. 아래 표의 `.venv\Scripts\python.exe`·`.venv/bin/python`은 저장소 클론 기준 표기이므로 플러그인 사용자는 공유 `.venv` 경로로 바꿔 실행하세요.

| 이름 | 언제 필요한가 | 설치 방법 | 없으면 |
|---|---|---|---|
| **`ffmpeg`**(`ffprobe` 포함) | YouTube 고화질 영상, 영상과 음성이 나뉜 Instagram 릴스, Groq로 영상이나 25MB 넘는 음성을 전사할 때, X 미디어 크기 재기 | Windows: `winget install --id Gyan.FFmpeg -e`<br>macOS: `brew install ffmpeg`<br>Debian·Ubuntu: `sudo apt install ffmpeg`<br>그 밖: [ffmpeg.org](https://ffmpeg.org/download.html) | YouTube는 화질이 낮은 파일 하나로 받거나 영상과 음성이 따로 남습니다. 그런 릴스는 영상 파일을 받지 못하고, 그런 전사는 건너뜁니다. X는 선언된 크기를 씁니다 |
| **Google Chrome** | 일반 웹의 JS 렌더, Threads, Facebook | [google.com/chrome](https://www.google.com/chrome/)<br>Threads·Facebook만 쓰면 Playwright Chromium으로도 됩니다(FULL 설치는 Chrome이 없으면 자동으로 넣음).<br>Windows: `.venv\Scripts\python.exe -m playwright install chromium`<br>macOS·Linux: `.venv/bin/python -m playwright install chromium` | 일반 웹은 정적 페이지만 읽습니다. Threads와 Facebook은 Chromium도 없으면 수집하지 못합니다 |
| **Deno**(YouTube용 JS 런타임) | YouTube 영상을 모든 화질에서 고를 때([yt-dlp 안내](https://github.com/yt-dlp/yt-dlp/wiki/EJS)) | Windows: `.venv\Scripts\python.exe -m pip install "yt-dlp[default,deno]"`<br>macOS·Linux: `.venv/bin/python -m pip install "yt-dlp[default,deno]"` | 일부 화질이 목록에서 빠집니다. 영상에 따라 내려받지 못할 수도 있습니다 |
| **`youtube-comment-downloader`** | YouTube 인기순 첫 댓글 | Windows: `.venv\Scripts\python.exe -m pip install youtube-comment-downloader`<br>macOS·Linux: `.venv/bin/python -m pip install youtube-comment-downloader` | 댓글만 빠지고 `meta.comments_label`이 `"fetch_failed"`가 됩니다 |
| **Aside 브라우저와 `aside` CLI** | Instagram 기본 수집, TikTok·Facebook `--collector aside` | 브라우저(macOS·Windows): [aside.com/download](https://aside.com/download)<br>CLI: Aside의 `Settings > Developers`에서 설치하거나 [공식 안내](https://docs.aside.com/help/developers)의 명령을 씁니다<br>그다음 Aside에서 쓸 사이트(Instagram·TikTok·Facebook)에 로그인합니다 | Instagram은 오류로 끝납니다. `--collector instaloader`를 직접 지정할 수 있습니다. TikTok·Facebook 기본 수집은 그대로 됩니다 |
| **Instagram 세션 파일** | Instagram `--collector instaloader`(계정 경고 위험은 아래 「알려진 한계」 참조). 패키지는 FULL에 들어 있습니다 | Windows (PowerShell): `$SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }; New-Item -ItemType Directory -Force -Path "$SipherHome\.sipher-auth" \| Out-Null; .venv\Scripts\python.exe -m instaloader --login <사용자이름> --sessionfile "$SipherHome\.sipher-auth\instagram-session"`<br>macOS/Linux (Bash): `SIPHER_AUTH="${SIPHER_HOME:-$HOME/.sipher}/.sipher-auth"; mkdir -p "$SIPHER_AUTH" && .venv/bin/python -m instaloader --login <사용자이름> --sessionfile "$SIPHER_AUTH/instagram-session"`<br>그다음 `~/.sipher/.env.local`(`SIPHER_HOME` 설정 시 `$SIPHER_HOME/.env.local`)에 `INSTAGRAM_SESSION_FILE=.sipher-auth/instagram-session`을 적습니다. `SIPHER_HOME` 없이 기존 저장소 폴더 `.env.local`을 계속 쓰는 경우 상대경로는 그 저장소 폴더 기준이므로, 세션 파일을 그 폴더에 두거나 절대경로로 적으세요 | 이 수집 방식을 쓸 수 없습니다 |
| **`browser_cookie3`** | Facebook `--auth-mode browser`(설치된 브라우저의 쿠키를 읽는 방식) | Windows: `.venv\Scripts\python.exe -m pip install browser_cookie3`<br>macOS·Linux: `.venv/bin/python -m pip install browser_cookie3` | 이 로그인 방식만 오류로 끝납니다. 다른 로그인 방식은 그대로 됩니다 |
| **로컬 전사 도구**(Windows 전용) | 음성을 Groq로 보내지 않고 이 PC에서 전사할 때 | sipher가 제공하는 설치본은 없습니다. 직접 준비한 폴더에 `.venv\Scripts\python.exe`와 `transcribe.py`를 두고, 그 경로를 `.env.local`의 `WHISPER_TRANSCRIBE_DIR`에 적습니다. `transcribe.py`는 `<파일> --lang <언어 또는 auto> --outdir <폴더>`를 받아 그 폴더에 `<파일 이름>.txt`(UTF-8)를 써야 합니다 | `GROQ_API_KEY`가 있으면 Groq로 전사하고, 없으면 건너뜁니다 |

### AI 에이전트 플러그인 설치·업데이트·확인 (Claude Code · Codex · Antigravity)

이 저장소 하나가 세 에이전트 공용 플러그인(스킬 `skills/sipher/SKILL.md`만 제공, 자동 실행 훅 0건)으로 동작합니다.

| 에이전트 | 설치 | 업데이트 | 확인 |
|---|---|---|---|
| **Claude Code** | `claude plugin marketplace add stepbyjason-lab/sipher`<br>`claude plugin install sipher@sipher` | `claude plugin marketplace update sipher`<br>`claude plugin update sipher@sipher` | `claude plugin list` |
| **Codex** | `codex plugin marketplace add stepbyjason-lab/sipher`<br>`codex plugin add sipher@sipher` | `codex plugin marketplace upgrade sipher` (Git 마켓플레이스)<br>`codex plugin add sipher@sipher` | `codex plugin list --json` |
| **Antigravity** | `agy plugin install https://github.com/stepbyjason-lab/sipher`<br>(또는 `git clone https://github.com/stepbyjason-lab/sipher.git ~/.gemini/config/plugins/sipher`) | `git -C ~/.gemini/config/plugins/sipher pull --ff-only` (클론 시) 또는 `agy plugin install` 재실행 | `agy plugin list --json` |

- **플러그인용 공유 설정·잠금(`SIPHER_HOME`, 기본 `~/.sipher`)**: Claude Code·Codex는 판이 올라갈 때마다 새 버전 캐시 폴더를 만듭니다. Sipher는 설정(`.env.local`)과 인증·잠금(`.sipher-auth/`)을 `SIPHER_HOME`(미설정 시 `~/.sipher`) 한 곳에 두어 판이 올라가도 설정·로그인 파일·동시 실행 잠금(`facebook-aside.lock`·`instagram-aside.lock`)·계정 경고 잠금(`instagram-account-warning.lock`)이 유지되고 세 에이전트가 같은 잠금을 공유합니다.
- **최초 설치·업데이트 뒤 파이썬 의존성 준비**: 플러그인 캐시 폴더 밖에 공유 가상환경(`SIPHER_HOME/.venv`, 기본 `~/.sipher/.venv`)을 한 번 만들어 두면 판이 올라가도 그대로 재사용할 수 있습니다. 설치된 플러그인 루트(`<plugin-root>`)에서 아래 명령을 실행하세요(`--venv-dir` / `-VenvDir` 생략 시 `SIPHER_HOME`이 있으면 `$SIPHER_HOME/.venv`, 없으면 `.venv`에 만듭니다).
  ```bash
  # macOS / Linux / Git Bash (Threads·Facebook·Instagram·X까지 쓰려면 lite 대신 full)
  bash "<plugin-root>/scripts/setup.sh" lite --venv-dir "${SIPHER_HOME:-$HOME/.sipher}/.venv"
  ```
  ```powershell
  # Windows PowerShell (전체 프로필은 -Profile full)
  $SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }
  powershell -ExecutionPolicy Bypass -File "<plugin-root>\scripts\setup.ps1" -Profile lite -VenvDir "$SipherHome\.venv"
  ```
- **의존성 누락 시 조치**: `ModuleNotFoundError`가 나면 CLI가 필요한 설치 명령을 안내하며 종료 코드 1로 끝납니다. 위 `setup.sh` / `setup.ps1` 명령(또는 `pip install -r requirements-lite.txt` / `requirements-full.txt`)으로 공유 가상환경을 채운 뒤 다시 실행하세요.

### 옛 폴더에서 플러그인으로 바꾸기

예전 git 클론 폴더에서 쓰던 설정·로그인 파일을 `SIPHER_HOME`(기본 `~/.sipher`)으로 옮길 때 **이미 있는 파일은 절대 덮어쓰지 않고** 복사합니다:

1. `.env.local`
2. `.sipher-auth/` 전체(하위 폴더와 `instagram-account-warning.lock` 포함)
3. 옛 `adapters/threads/threads_cookies.json` → `~/.sipher/.sipher-auth/threads_cookies.json`

**Windows (PowerShell)**

```powershell
$OldDir = "<옛-sipher-폴더-경로>"   # 예: "$HOME\sipher"
$SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }
$TargetAuth = Join-Path $SipherHome ".sipher-auth"
New-Item -ItemType Directory -Force -Path $TargetAuth | Out-Null

# 1) .env.local
$envSrc = Join-Path $OldDir ".env.local"
$envDst = Join-Path $SipherHome ".env.local"
if ((Test-Path -LiteralPath $envSrc -PathType Leaf) -and -not (Test-Path -LiteralPath $envDst)) {
    Copy-Item -LiteralPath $envSrc -Destination $envDst
}

# 2) .sipher-auth/ 전체 (하위 폴더·instagram-account-warning.lock 포함)
$oldAuth = Join-Path $OldDir ".sipher-auth"
if (Test-Path -LiteralPath $oldAuth -PathType Container) {
    $oldAuthFull = (Resolve-Path -LiteralPath $oldAuth).Path.TrimEnd('\', '/')
    Get-ChildItem -LiteralPath $oldAuthFull -Recurse -File -Force | ForEach-Object {
        $rel = $_.FullName.Substring($oldAuthFull.Length).TrimStart('\', '/')
        $dst = Join-Path $TargetAuth $rel
        if (-not (Test-Path -LiteralPath $dst)) {
            $dstDir = Split-Path -Parent $dst
            if (-not (Test-Path -LiteralPath $dstDir)) {
                New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
            }
            Copy-Item -LiteralPath $_.FullName -Destination $dst
        }
    }
}

# 3) 옛 adapters/threads/threads_cookies.json -> ~/.sipher/.sipher-auth/threads_cookies.json
$thSrc = Join-Path $OldDir "adapters\threads\threads_cookies.json"
$thDst = Join-Path $TargetAuth "threads_cookies.json"
if ((Test-Path -LiteralPath $thSrc -PathType Leaf) -and -not (Test-Path -LiteralPath $thDst)) {
    Copy-Item -LiteralPath $thSrc -Destination $thDst
}
```

**macOS / Linux (Bash)**

```bash
OLD_DIR="<옛-sipher-폴더-경로>"   # 예: "$HOME/sipher"
SIPHER_HOME_DIR="${SIPHER_HOME:-$HOME/.sipher}"
TARGET_AUTH="$SIPHER_HOME_DIR/.sipher-auth"
mkdir -p "$TARGET_AUTH"

# 1) .env.local
if [ -f "$OLD_DIR/.env.local" ] && [ ! -e "$SIPHER_HOME_DIR/.env.local" ]; then
    cp -p "$OLD_DIR/.env.local" "$SIPHER_HOME_DIR/.env.local"
fi

# 2) .sipher-auth/ 전체 (하위 폴더·instagram-account-warning.lock 포함)
old_auth="${OLD_DIR%/}/.sipher-auth"
if [ -d "$old_auth" ]; then
    find "$old_auth" -type f -print0 | while IFS= read -r -d '' src; do
        rel="${src#"$old_auth/"}"
        dst="$TARGET_AUTH/$rel"
        if [ ! -e "$dst" ]; then
            mkdir -p "$(dirname "$dst")"
            cp -p "$src" "$dst"
        fi
    done
fi

# 3) 옛 adapters/threads/threads_cookies.json -> ~/.sipher/.sipher-auth/threads_cookies.json
if [ -f "$OLD_DIR/adapters/threads/threads_cookies.json" ] && [ ! -e "$TARGET_AUTH/threads_cookies.json" ]; then
    cp -p "$OLD_DIR/adapters/threads/threads_cookies.json" "$TARGET_AUTH/threads_cookies.json"
fi
```

**이관 뒤 확인 (`<plugin-root>`에서 실행; `fast_scrape` import에는 FULL 가상환경 필요)**

```powershell
# Windows PowerShell
$SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }
& "$SipherHome\.venv\Scripts\python.exe" -c "from core import paths; from adapters.threads import fast_scrape; print('env:', paths.env_file()); print('ig_session:', paths.login_path('INSTAGRAM_SESSION_FILE')); print('threads:', fast_scrape._cookie_file()); print('locks:', [str(p) for p in paths.account_warning_lock_candidates() if p.exists()])"
```

```bash
# macOS / Linux (Bash)
"${SIPHER_HOME:-$HOME/.sipher}/.venv/bin/python" -c "from core import paths; from adapters.threads import fast_scrape; print('env:', paths.env_file()); print('ig_session:', paths.login_path('INSTAGRAM_SESSION_FILE')); print('threads:', fast_scrape._cookie_file()); print('locks:', [str(p) for p in paths.account_warning_lock_candidates() if p.exists()])"
```

옛 폴더는 바로 지우지 마세요. 플러그인이 기대한 `.env.local`·로그인 파일·경고 잠금을 정상적으로 읽는지(그리고 `.env.local` 안에 옛 폴더를 가리키는 절대경로가 없는지) 확인한 뒤 정리하세요.

### 로그인 파일

로그인이 필요한 플랫폼은 쿠키·세션 파일 경로를 `SIPHER_HOME/.env.local`(기본 `~/.sipher/.env.local`, `SIPHER_HOME` 미설정이고 sipher 폴더에 기존 `.env.local`이 있으면 그대로 사용) 또는 같은 이름의 환경변수에서 읽습니다. 상대경로는 실제 읽는 `.env.local`이 있는 폴더 기준입니다. 로그인 파일과 공유 잠금은 `SIPHER_HOME/.sipher-auth/`(기본 `~/.sipher/.sipher-auth/`)에 두세요 — git이 무시하므로 커밋되지도, 배포판에 실리지도 않습니다. 새 Instagram 계정 경고 잠금도 홈 `.sipher-auth/`에 기록되며, `SIPHER_HOME` 미설정 시에는 홈과 현재 sipher 루트 양쪽을 모두 검사해 어느 한쪽이라도 잠금이 있으면 세션 요청을 차단합니다. 명령줄 옵션(`--profile-dir` 등)을 주면 이 키보다 우선합니다.

| 플랫폼 | 키 | 넣을 것 |
|---|---|---|
| X | `X_COOKIES_FILE` | x.com에 로그인한 브라우저에서 내보낸 넷스케이프 형식 쿠키 파일 |
| Threads | `THREADS_COOKIES_FILE` | 로그인 쿠키 파일. `python -m adapters.threads.threads_scraper_v2 --login`이 쓰는 JSON, 브라우저 확장이 내보낸 JSON, 넷스케이프 cookies.txt 중 무엇이든 됩니다 — 내용을 보고 가립니다. `THREADS_COOKIES_FILE`·`SIPHER_HOME`이 모두 없을 때 기존 `adapters/threads/threads_cookies.json`이 이미 있으면 그대로 쓰고, 없으면 `~/.sipher/.sipher-auth/threads_cookies.json`(`SIPHER_HOME` 설정 시 `$SIPHER_HOME/.sipher-auth/threads_cookies.json`)에 저장·조회하며 `--login` 때 부모 폴더를 자동 생성합니다 |
| Facebook | `FACEBOOK_PROFILE_DIR` | persistent 로그인의 브라우저 프로필 폴더 |
| Facebook | `FACEBOOK_COOKIES_FILE` | `cookies_txt` 로그인용 넷스케이프 쿠키 파일. `--auth-mode`를 주지 않으면 모드를 자동으로 고릅니다 — 순서는 `adapters/facebook/auth.py`의 `resolve_auth_mode()` |
| Instagram (기본) | `SIPHER_ASIDE_EXE` | `aside` CLI 실행 파일 절대경로(선택; **환경변수 전용**, `.env.local`에서는 읽지 않음). 미설정·빈 값이면 `PATH`의 `aside` 다음으로 `~/.aside/cli/aside.exe` 확인. `aside` 설치 및 Instagram 로그인 필요 |
| Instagram (명시 선택) | `INSTAGRAM_SESSION_FILE` | `--collector instaloader` 명시 선택 시에만 필요(기본 Instagram 경로는 `aside` 사용). instaloader 세션 파일(`instaloader --login <user>`가 만듭니다) |

```bash
# .env.local
X_COOKIES_FILE=.sipher-auth/x_cookies.txt
THREADS_COOKIES_FILE=.sipher-auth/threads_cookies.json
FACEBOOK_PROFILE_DIR=.sipher-auth/facebook-profile
# --collector instaloader 명시 선택 시에만 사용:
# INSTAGRAM_SESSION_FILE=.sipher-auth/instagram-session
```

`SIPHER_ASIDE_EXE`(Instagram 기본·TikTok·Facebook `--collector aside`용)는 `.env.local`이 아니라 프로세스 환경변수에서만 읽습니다.

X는 로그인한 세션에만 대화를 내주므로 X 어댑터에는 쿠키가 필요합니다:

```bash
python -m core fetch "https://x.com/someone/status/XXXX" --json
```

로그인 파일은 로그인 세션 그 자체입니다 — `.sipher-auth/`에 두고 절대 커밋하지 마세요.
`X_COOKIES_FILE`을 설정하지 않았거나, 가리키는 파일이 없거나, 쿠키가 만료됐으면 `AuthRequired` 오류로 끝납니다. X 다운로드는 `gallery-dl`(LITE에 이미 설치됨)을 쓰고, 시스템에 `ffprobe`가 있으면 받은 미디어의 실제 크기를 잽니다(`meta.media_files[].size_source`가 `probe`). 없으면 X가 선언한 크기를 쓰고 `size_source`는 `sidecar`입니다.

---

## 언어

파이프라인은 **언어 중립**이며 사용자에게 자동으로 맞춰집니다:

- **OCR을 처음 실행할 때 OS locale을 자동 감지**해 `.env.local`에 `SIPHER_LANG`으로 저장합니다 — 언제든 직접 수정 가능(예: `SIPHER_LANG=en`, `ja`, `ko`).
- 비전 OCR이 이 설정을 따릅니다. 한국어는 한국어 전용 프롬프트, 그 외 언어는 언어중립 프롬프트를 씁니다.
- 전사는 파일마다 말하는 언어를 자동 감지합니다. 언어를 정하려면 `SIPHER_TRANSCRIBE_LANG`을 적습니다(예: `SIPHER_TRANSCRIBE_LANG=en`).
- CLI 도움말과 `.env.example`은 한/영 병기입니다.

---

## 알려진 한계

- **Instagram 기본 `aside` CLI 필요**: Instagram 기본 수집 경로는 `aside` CLI 설치와 Instagram 로그인이 필요합니다. `aside`가 설치되지 않았거나 로그인되지 않은 환경에서는 `--collector instaloader`를 직접 지정해야 합니다(`INSTAGRAM_SESSION_FILE` 필요, 자동 폴백 없음).
- **Instagram `--collector instaloader` 계정 경고·잠김 위험**: 쿠키·세션 경로인 `--collector instaloader`는 Instagram이 자동화 요청으로 판단해 계정 경고나 로그인 차단, 계정 잠금으로 이어질 수 있습니다. 공식 문서에서도 짧은 시간 안에 자주 재실행하면 429 임시 차단(*"prone to cause a 429"*, *"temporary ban"*)이 생기기 쉽고, 인증 활동이 의심되면 체크포인트(*"Instagram suspects authentication activity on your account"*)가 뜰 수 있다고 안내합니다([Instaloader Troubleshooting](https://github.com/instaloader/instaloader/blob/master/docs/troubleshooting.rst), MIT).
- **Facebook 주소와 길이**: 릴스는 기본 경로에서 영상과 음성을 두 파일로 저장합니다. 댓글·답글은 기본 경로(`--smart` ON)와 `--collector aside` 릴스 경로 모두 수집하지만, Facebook 화면이 더 주지 않거나 성장 정지(`stopped_no_growth`)·부분 묶음 실패가 나면 `meta.comments_label`이 `partial`이 될 수 있고 패널이 끝내 준비되지 않으면 `fetch_failed`로 남습니다. `fb.watch`·`fb.com` 주소는 받지 않습니다. `facebook.com` 주소나 글의 「공유」에서 복사한 링크(`/share/…`)를 넣으세요. `/videos/`·`/watch` 영상 가운데 영상과 음성이 조각으로 나뉘어 오는(DASH) 것은 내려받지 못합니다. 본문은 앞 5,000자까지, 사진은 80장까지 받습니다.
- **TikTok `403 Forbidden`**: 기본 `gallery-dl` 경로는 403을 만나면 자동으로 다시 시도합니다. 그래도 막히면 `blocked` 오류로 끝나니 잠시 뒤 다시 실행하세요. `--collector aside`를 읽기 전용 대안으로 선택할 수 있으나 미디어는 받지 않으며, 로그인·캡차·계정 경고 화면이 나오면 멈춥니다.
- **YouTube 댓글**: `youtube-comment-downloader`가 없거나([따로 설치할 것](#따로-설치할-것)) 조회가 막히면 `meta.comments_label`이 `"fetch_failed"`가 됩니다. 영상과 설명 등 나머지 결과는 그대로 돌려줍니다.
- **일반 웹의 「완전수집」 표시 한계**: 로그인·동의 화면이 200자를 넘고 원래 글보다 짧게 오면 꼬리말에 `완전성: 완전수집`으로 적힐 수 있습니다. 메뉴만 200자를 넘는 페이지에서 스크립트가 조용히 실패한 경우도 같습니다. 본문이 기대와 다르면 주소를 브라우저로 열어 확인하세요.
- **로컬 파일 입력 범위**: 지원하는 26개 확장자(문서 9·텍스트 2·이미지 6·음성 5·영상 4) 밖의 파일(예: `.epub`)과 디렉토리 입력은 지원하지 않습니다. 문서 안의 그림이나 스캔 PDF에는 OCR이 자동으로 걸리지 않으므로 이미지로 변환해 넣으세요.
- **다중 이미지 OCR 외부 판정기 지연**: 외부 무료 비전 판정기(judge)가 HTTP 오류(예: 410·503)나 시간 초과를 반환하면 이미지가 여러 장(예: 8~9장)인 게시물에서 크게 지연되거나 `OCR_POST_DEADLINE`에 걸릴 수 있습니다. 본문과 미디어만 필요할 때는 `--no-ocr`를 사용하세요.

---

## 문서

| 문서 | 내용 |
|---|---|
| [CHANGELOG.md](CHANGELOG.md) | 판별 업데이트 로그(사용자 관점 변경 내역) |
| [README.md](README.md) | 영어 사용·설치 안내 |
| [adapters/README.md](adapters/README.md) | 어댑터 목록·라이선스 |

---

## 라이선스

[MIT](LICENSE). vendored·third-party 컴포넌트는 각자 라이선스를 유지합니다 — `LICENSE`의 *Third-party components* 절과 [adapters/README.md](adapters/README.md) 참조.
