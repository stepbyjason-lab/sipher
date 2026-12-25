<!-- Language: English · [한국어](README.ko.md) -->

# Sipher

> **Current public release: v0.1.12**
>
> **What changed in v0.1.12**
> - Generic web: menus and footers are left out of the body, a false challenge-page detection is fixed, and a failed fetch saves nothing and exits with code 1.
> - Facebook: a new opt-in path, `--collector aside`, reads a single post through your Aside browser. The default collector is unchanged.
> - Markdown output: now includes author follow-ups and quoted posts, and its footer names steps that failed or were skipped.

**Throw any URL or file at it — get back clean, normalized content.**<br>
**아무 URL이나 파일을 던지면 — 깨끗하게 정규화된 콘텐츠로 돌려줍니다.**

Sipher is a single entry point for pulling content out of social media, the web, and
local files. Instead of remembering which scraper works for which platform, you run
one command and get a consistent, structured result every time.

Sipher는 SNS·웹·로컬 파일에서 콘텐츠를 꺼내는 **단일 진입점**입니다. 어느 플랫폼에
어느 스크래퍼를 써야 하는지 매번 고민할 필요 없이, 명령 하나로 항상 같은 구조의
결과를 얻습니다. ([한국어 문서 전체 보기 →](README.ko.md))

**All AI enrichment (vision OCR, speech transcription) runs on free tiers and local
models — $0 in API costs on the default setup. Paid APIs are strictly opt-in.**<br>
**AI 보강(비전 OCR·음성 전사)까지 전부 무료 티어 + 로컬 모델로 — 기본 설정 기준
API 비용 $0. 유료 API는 직접 켜야만 동작하는 옵트인입니다.**

> **Sipher** = *siphon* (pull it in) + *(de)cipher* (clean it up).
> Siphon any URL, decipher it into clean content.

```bash
python -m core fetch "https://www.threads.net/@someone/post/XXXX"
```

```
→ body text, comments, media, and metadata —
  as readable Markdown (default) or structured JSON (--json)
```

---

## Why

Every platform needs a different tool — `yt-dlp` for YouTube, `gallery-dl` for TikTok,
a headless browser for Threads, a mobile API for Naver Blog. You end up picking (and
mis-picking) a different scraper every time.

Sipher fixes that with **one rule: give it a URL, it routes to the right extractor.**

- **One interface, every source.** 7 platforms + a generic web fallback + local files,
  all returning the *same* normalized shape.
- **Deterministic-first, $0.** Typed text is read straight from the page (free).
  Text in images goes through a free vision-OCR ensemble. Audio/video goes through
  local speech transcription with a free Groq fallback. Even the heavy AI is free by default —
  see "The free AI stack" below.
- **Honest by design.** Every result's `meta` is labeled with what actually happened
  (use `--json` to see it) — `done`, `partial`, `fetch_failed`, `skipped_no_tool`. No silent failures, no faked
  "success" when a step was skipped or blocked.
- **A thin router, not a rewrite.** Sipher wraps battle-tested tools; it doesn't
  reimplement scraping.

---

## The free AI stack — $0 by default

Sipher's AI enrichment is designed to run **end-to-end without a paid key**. It buys
reliability by stacking *free providers* (a multi-provider ladder), not by adding a
credit card.

| Stage | How it runs | Cost |
|---|---|---|
| Body & comments | Deterministic parsing — no LLM, read straight from the page | Free |
| Image OCR | **Writer/judge roster**, configured in `.env.local` (`OCR_CANDIDATES`/`OCR_JUDGES`, `provider:model` lists — no roster is built into the code). The first healthy writer produces one candidate; the first healthy judge inspects the image and corrects it — no unjudged result, no majority vote. Two providers are supported, `google` (Google AI Studio) and `nim` (NVIDIA NIM); OCR runs once an API key and both lists are set (see `.env.example`) | Free tier |
| Audio/video transcription | **Local first**: local speech-to-text tool ([Install separately](#install-separately)) → **free fallback**: Groq free-tier transcription (auto-fallback across free-tier buckets on quota). Video gets its audio extracted via `ffmpeg` before upload, so `ffmpeg` is required, and the extracted audio must be 25 MB or smaller | Local / free tier |
| Paid fallback | Considered only after every configured free writer is exhausted; set `OCR_PAID_FALLBACK`, `ANTHROPIC_API_KEY` and the model env var (required, no built-in default; see `.env.example`) to opt in. The result still passes through `OCR_JUDGES` | Opt-in |

- When a free quota runs out, sipher leaves an **honest skip/degrade label** instead
  of silently charging you.
- The NVIDIA NIM key is free at [build.nvidia.com](https://build.nvidia.com), no card required.

---

## What it can do

| Source | What you get |
|---|---|
| **Threads** | Post body plus root-author follow-ups and full rich-text cards by default. Root-author follow-ups are returned in the author's posting-time order when source timestamps are available. Continuation resolution reports stderr progress and returns an honest `partial` result after its 45-second budget; it follows up to 8 pages per fetch. Use `--all-comments` for visible replies (this skips the search for further follow-ups), `--auto` for conditional deep crawl, or `--deep` to crawl the reply tree (up to 100 pages by default; change it with `--max-pages`). |
| **YouTube** | Description, chapters, metadata, video, subtitle files, `--from-start` (live from the beginning). Korean or English subtitles are also returned as text when the video has them (change the languages with `--sub-langs`; `--no-transcribe` turns this off). The top comment is included when `youtube-comment-downloader` is installed, and choosing from every format needs Deno and `ffmpeg` ([Install separately](#install-separately)). Live-chat replay has its own command: `python -m adapters.youtube.cli fetch <URL> --with-chat --media-dir DIR`. |
| **Facebook** | Body, **full-size photos** (opens the photo page of each picture shown in the post), video, and the **first comment** (`meta.comments_label` tells how that went). For pictures folded behind `+N`, add `--deep`: it also opens the photo-set page, which can bring in album photos from outside the post. Accepts posts (`/posts/`, `permalink.php`), group posts (`/groups/<group>/permalink/<number>`), photos, videos (`/videos/`, `/watch`), reels (`/reel/<number>`) and share links (`/share/…`). `meta.post_kind` (`reel`, `video` or `post`, decided from the URL) and `meta.post_video_count` (videos inside the post itself; `null` when unknown) tell a photo post from a video post — `meta.video_count` still counts every video the page loaded, including recommended ones. Reels download as the video track (the highest quality among the tracks the page loaded) plus its audio track, as separate files, and their comments are not collected. **Opt-in path (`--collector aside`)**: only when you pass it, reads one post, reel, video or photo URL through an Aside browser logged in to Facebook, without a cookie file (no profiles or timelines). It gets original-size photos (including those behind `+N`), video and the first comment; a reel's first comment is not collected. It runs one at a time, at least 60 seconds apart and at most 10 posts per hour, stays 20–40 seconds on each post (6–12 seconds per photo), and stops at once on a login, warning or block screen. Requires the `aside` CLI ([Install separately](#install-separately)). |
| **Instagram** | Caption, first comment, original photos/reels, metadata. **Default path (`--collector aside`)**: read-only collection via your logged-in Aside browser with cookie-free 1x original media download (DASH video+audio merged losslessly via `ffmpeg`, no re-encoding). Accepts one `https://` post (`/p/`) or reel (`/reel/`, `/reels/`) URL at a time; the adapter enforces a 1-at-a-time lock, at least 15 seconds between posts, and at most 10 posts per hour (reporting next retry time on limit without queuing or cookie fallback) and stops immediately on any warning, login wall, or block. Requires the `aside` CLI (`PATH` or `SIPHER_ASIDE_EXE`) and an Instagram login in Aside ([Install separately](#install-separately)). **Explicit cookie path (`--collector instaloader`)**: when `aside` is not installed or not logged in, pass `--collector instaloader` explicitly (opt-in only, no automatic fallback). **Account risk warning**: Instagram may treat cookie/session requests as automated activity and trigger account warnings, login blocks, or locks (the maintainer has experienced account warnings/locks on this path; see [Instaloader Troubleshooting](https://github.com/instaloader/instaloader/blob/master/docs/troubleshooting.rst) on 429 temporary bans and checkpoint challenges). If an account warning (`feedback_required`, spam, 429, checkpoint, forced login) occurs, sipher writes `.sipher-auth/instagram-account-warning.lock` and blocks session requests until you delete that file. |
| **TikTok** | Caption, stats, metadata and the video; for photo posts, every photo plus the sound. Accepts post URLs and share short links (`vm.tiktok.com`, `vt.tiktok.com`, `tiktok.com/t/…`). Comments are not collected. `--collector aside` is an opt-in, read-only collection of the caption and the comments visible on the page (up to 20) through your Aside browser (no media download; takes a full post URL, not a short link): it needs the `aside` CLI on `PATH` (or `SIPHER_ASIDE_EXE`) and a browser already logged in to TikTok ([Install separately](#install-separately)). Keep it to **2 requests per account per day** (KST) — sipher keeps no counter, so track it yourself. It stops on login, captcha or account-warning screens. |
| **X** | Post body, the author's own follow-up posts (`author_thread[]`), quoted posts (`quoted[]` — a quoted article comes with its title, cover and images), the author's replies and other users' replies (`comments[]`, each tagged `kind`), and original-resolution photos and video. Posting times come as `created_at_utc` (ISO 8601 UTC, `null` when unknown), and every `media_files[]` entry carries an `origin` (`self`, `quoted:<id>`, `comment:<id>`) so quoted or reply images are not read as the post's own. **X login cookies required** (`X_COOKIES_FILE`, see "Login files" below) — without them you get an explicit `AuthRequired` error, never an empty success. `--max-replies N` (default 100) caps other users' replies only. |
| **Naver Blog** | Body and metadata of one post, plus images at the largest size Naver serves (up to 966 px wide for in-body photos, originals for attachments and banners). Comments are not collected. For a whole blog, use `python -m adapters.naver_blog.cli scrape <blog ID>`. (Pure standard library — zero dependencies.) |
| **Any web article** | Generic fallback for anything the 7 platforms don't cover. Two-tier: fast static fetch → JS rendering when the page is an SSR shell (needs Google Chrome or Playwright Chromium; [Install separately](#install-separately)). Built-in SSRF defense. Menus and footers marked up with `nav`/`header`/`footer`/`aside` are left out of the body (`nav` everywhere, the other three outside `main`/`article`). A failed or blocked fetch (challenge page, error status) saves nothing and exits with code 1. |
| **Local files** | Documents (PDF, DOCX, PPTX, XLS, XLSX, CSV, TXT, MD) → extracted text; images (JPG, PNG, WEBP, GIF, BMP) → OCR; audio/video (MP3, M4A, WAV, AAC, OGG, MP4, MOV, MKV, WEBM) → transcription. OCR does not run on pictures inside documents or on scanned PDFs — convert those to images first. |

### Smart extraction (default ON) & enrichment overrides

- `--smart` (default ON) / `--no-smart` — by default, `fetch` downloads media and
  runs OCR, transcription, and first-comment collection where supported. Pass
  `--no-smart` to disable automatic enrichment and opt in with `--download`, `--ocr` and
  `--transcribe`. Local audio/video files are transcribed even with `--no-smart`; pass
  `--no-transcribe` to stop that.
- `--ocr` / `--no-ocr` — force image OCR on or off. A single configured writer
  produces a candidate and a configured judge corrects it against the image (no NIM
  key → a Google entry in your judge roster is used); see "The free AI stack"
  above for the writer/judge roster mechanism.
- `--transcribe` / `--no-transcribe` — force audio/video transcription on or off.
  Local transcription first; if it's missing or fails, **auto-falls back to free Groq
  transcription** — a machine with no GPU can still transcribe with a Groq key
  and `ffmpeg`. The audio is sent to Groq in that case.

### Image-first posts: background music is not a transcript

Photo posts, card-news and carousels on Instagram, Facebook and TikTok often carry
background music. Sipher does not transcribe it: `transcript` stays `null`,
`meta.transcript_label` is `skipped_ambient_audio`, and the audio files are listed in
`meta.ambient_audio_paths`. These platforms also get `meta.content_primary`
(`visual`, `mixed`, `spoken`, or `null` when the media count is unknown); only `visual`
posts skip transcription.

### Transcription results: labels, errors, quality

`meta.transcript_label` tells you what happened to the audio, so an empty transcript is
never ambiguous. Besides `done`, `partial`, `failed` and the skip labels:

- `none` — there is no audio or video to transcribe.
- `not_downloaded` — the post has a video, but its file could not be downloaded.
- `no_audio` — every video that was downloaded has no audio track. Nothing is sent to a
  transcriber, and the file paths are listed in `meta.no_audio_paths`. If only some
  videos are silent that way, they are left out of the count and the label comes from the
  rest.
- `no_speech` — the audio track exists and transcription succeeded, but no speech was
  left. `transcript` is `""` (not `null`).
- `not_requested` — the step was switched off (`--no-transcribe`, or `transcribe=False`
  from Python), so it was not attempted. `meta.ocr_label` uses `not_requested` the same
  way (`--no-ocr`). An adapter's own label
  for that key (for example YouTube's) is left as it is.

When a file fails, `meta.transcript_errors` lists it: `media_path`, a `reason`, and
`attempts` — one `{backend, reason}` entry per backend that was tried (`local`, then
`groq`). The key is absent when nothing failed. `reason` is one of `no_audio_stream`,
`app_blocked`, `decode_failed`, `timeout`, `upload_unavailable`, `rate_limited`, `auth`,
`network`, `http_5xx`, `bad_response`, `missing_file`, `unexpected`, `other`.

`meta.transcript_quality` has one entry per file that was transcribed successfully:
`media_path`, `backend`, `no_speech`, `dropped` (how many segments were removed) and
`segments`. When Groq returns per-segment signals (`no_speech_prob`, `avg_logprob`,
`compression_ratio`), segments that the signals mark as non-speech are removed from the
text, and they stay in `segments` with `dropped: true` and their text so you can restore
one. Phrases that are often transcribed by mistake during silence (Korean for "thank you" and
"see you in the next video") are removed the same way when the signals support it, with
`drop_reason: "hallucination_phrase"`. If the response has no usable signals, nothing is removed and `segments` is `null`.
The local backend has no per-segment signals; when its `.srt` is present it only removes
repeat bursts (the same text in 3+ segments averaging under 0.2 s each — the first one is
kept) and lists every segment in `segments`, removed ones with `drop_reason: "repeat_burst"`.
If the `.srt` is missing or malformed, nothing is removed and `segments` is `null`. A file whose text comes back
empty counts as `no_speech`.

### OCR failures: `meta.ocr_errors`

When OCR fails on one or more images, `meta.ocr_errors` lists each failed image:
`media_path`, a `reason`, and `attempts` — one `{provider, reason}` entry per failed
provider call (writers and judges, including the paid fallback if it was tried). The key
is absent when no image failed. `reason` is one of `timeout`, `http_5xx`, `http_4xx`,
`bad_json`, `bad_response`, `network`, `rate_limited`, `quota_exhausted`,
`empty_response`, `writer_failed`, `judge_failed`, `file_missing`, `deadline`,
`unexpected`, `other`. `meta.ocr_label` is `done` only when every downloaded image
succeeded — even if the adapter declared fewer images than it actually downloaded.

Two rules keep a slow provider from stalling a post:

- **Repeated timeouts** — if the same provider and model time out twice in a row on one
  post, it is skipped for the rest of that post. In a failed image's `attempts`, the skip
  appears as `reason: "timeout_skipped"`. The next post starts fresh.
- **Post deadline** — `OCR_POST_DEADLINE` (default 900 seconds, `0` = no deadline) caps
  the OCR of one post. Once it passes, no provider is called again; a call already in
  flight is allowed to finish. Images the deadline cut off are listed with
  `reason: "deadline"`, and `meta.ocr_label` is `partial` or `failed`.

### When part of a fetch fails

A failure in one step does not discard what was already collected:

- **YouTube** — if the media folder cannot be created, the title, description and
  chapters are still returned and `meta.video_label` (and `meta.chat_label` when chat was
  requested) is `download_failed`.
- **OCR wait budget** — waiting out a rate-limit cool-down is capped by `OCR_MAX_TOTAL_WAIT`
  (default 600 s) **per post**; the next post starts with a full budget.
- **TikTok** — when gallery-dl returns no metadata, the error keeps its original sentence
  and adds the cause gallery-dl reported: `: <kind> — <explanation> (gallery-dl: <evidence line>)`.
  `kind` is one of `content_restricted` (login needed or limited audience), `region_locked`,
  `not_found` (missing or deleted), `rate_limited` (HTTP 429 — try again later), `blocked`
  (access refused, HTTP 403 — try again later), `challenge` (TikTok's bot check was not passed — may be
  temporary, worth retrying) or `unknown` (gallery-dl left no known cause).
- **Paid-fallback prompt** — when every configured free writer is exhausted, an
  interactive terminal is asked once, `[y/N/always]`, whether to use the paid fallback. `y`
  applies to this run only; `always` saves the setting to `.env.local`, so later runs use the
  paid fallback without asking. No answer within
  60 seconds counts as "no" and the fetch moves on; the question is not repeated in the
  same process.

### Threads progress and partial results

Threads progress events are emitted as JSON Lines on **stderr**; stdout stays the final
Markdown or JSON result. A result with
`meta.author_thread.resolution.status == "partial"` is not a fetch failure: the root post
and collected author follow-ups are valid, while `partial_reason` and
`unresolved_candidates` explain what remained unresolved before the continuation time budget.
During a `--deep` crawl, a human-readable progress bar is also written to stderr alongside the
JSON Lines.

Python callers can pass `progress=callback` to `core.fetch()` or
`adapters.threads.fetch()` to receive the same lifecycle event dictionaries directly.

### Threads posting time

The Threads result carries each post's original posting time as `created_at_utc`
(ISO 8601 UTC, e.g. `2025-08-28T03:12:45+00:00`) in the root `meta`, in every
`author_thread[]` item and in every comment. It is `null` when the source gives no time —
it is never filled with `fetched_at`, which is the time sipher collected the page.

### Threads root-author order

`author_thread[]` preserves the root author's posting-time order rather than the order in
which GraphQL or continuation requests discovered the posts. If two posts have the same
source time, or a source time is unavailable, their original discovery order is retained.
This ordering does not reconstruct the full nested reply tree; `comments[]` remains
unsorted.

### Restricted Threads posts

For some Threads posts a logged-out browser gets "This content isn't available to everyone"
instead of the post. In the default and `--auto` modes sipher recognises that page and stops with
`root_not_found: content_restricted` (progress event `collection_failed`,
`reason: content_restricted`) instead of a generic "root post not found". A login may be
needed: set a cookie file (`THREADS_COOKIES_FILE`, created with
`python -m adapters.threads.threads_scraper_v2 --login` — see "Login files" below) and fetch
again. The restriction can also be regional or audience-based, so a login is not guaranteed
to open it.

---

## Built on — sources & credits

This is what "wraps battle-tested tools" actually means. Per platform, here is what
runs underneath — and what the author wrote from scratch vs. open source:

| Platform | Based on | Home-grown / modified |
|---|---|---|
| **Threads** | fork of [vdite/threads-scraper](https://github.com/vdite/threads-scraper) (MIT) | 3 modifications in [our fork](https://github.com/stepbyjason-lab/threads-scraper): media extraction & download, target-thread scoping (drops recommended-feed noise), fast/deep tiered dispatcher. Sipher adds rich-text preservation, root-author continuation progress, and honest partial results; full discussion crawling is opt-in. |
| **YouTube** | [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense) | Thin wrapper — only the `--from-start` / live-chat-replay wiring and normalization are ours |
| **Facebook** | **Written by the author** | Full-size photo recovery, `--deep` photo-set expansion, reel video and audio, first-comment collection |
| **Instagram** | Aside browser CLI (default, read-only) / [instaloader](https://github.com/instaloader/instaloader) (MIT, opt-in via `--collector instaloader`) | Read-only Aside collection + cookie-free 1x original media download (lossless `ffmpeg` DASH merge) + self-enforced rate/lock limits; explicit `instaloader` cookie path with honest access-label & warning-lock layer |
| **TikTok** | [gallery-dl](https://github.com/mikf/gallery-dl) (GPL-2.0) | Called across a subprocess boundary (no code linkage) |
| **X** | [gallery-dl](https://github.com/mikf/gallery-dl) (GPL-2.0) | Called across a subprocess boundary, same as TikTok. Splitting the conversation into body / author thread / quoted posts / replies, the reply cap and the cookie-error handling are ours |
| **Naver Blog** | **Written by the author** | Pure standard library (zero deps) — mobile API + images at the largest size Naver serves |
| **Generic web** | [fivetaku/insane-search](https://github.com/fivetaku/insane-search) engine (MIT, vendored) | Tier 1 (WAF grid, SSRF defense) is the engine, with its output encoding, yt-dlp call and challenge-page check (`validators.py`) changed. Tier 2 JS-render and auto-escalation are ours |

Vendored code is tracked with a `_SOURCE.md` (upstream, commit SHA, modification log)
and the original `LICENSE` in each adapter folder — details in
[adapters/README.md](adapters/README.md).

---

## Output shape

One normalized schema, no matter the source:

```json
{
  "source": "...",
  "platform": "threads | youtube | facebook | instagram | tiktok | naver_blog | x | web | local",
  "body_text": "...",
  "comments": [ { "author": "...", "text": "...", "likes": 0 } ],
  "ocr_text": [ { "media_path": "...", "text": "..." } ],
  "transcript": "... or null",
  "media_paths": [ "media/..." ],
  "meta": { "...": "honest labels + platform metadata" }
}
```

Some platforms add keys to this shape: Threads and X return `author_thread[]` (the
author's own follow-up posts), and X also returns `quoted[]` (quoted posts).
Comment like counts are in `votes` for YouTube and in `likes_count` for the default Instagram path.
X's `meta.media_files` describes downloaded files, including their measured
`width`/`height` when available.

Human-readable Markdown is the default; add `--json` for the machine shape,
`--out FILE` to write to disk. Markdown carries the body, author follow-ups (`author_thread[]`), quoted
posts (`quoted[]`), comments, media paths, OCR text and transcript; its footer names steps that failed
or were skipped. Use `--json` for the full structure, including every `meta` label. `--smart` is enabled by default (automatically runs media
download, OCR, transcription, and first-comment collection where supported); use
`--no-smart`, `--no-ocr`, or `--no-transcribe` to turn them off, and
`--collector aside|instaloader` to select a collector explicitly.

---

## Quick start

Requires Python 3.10 or later.

```bash
git clone <repo-url> sipher
cd sipher

# LITE (default) or FULL profile — creates a venv and installs deps
bash scripts/setup.sh lite       # bash (Git Bash on Windows)
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Profile lite  # Windows PowerShell

# Run
.venv/bin/python -m core fetch "<URL or file path>"
# Windows: .venv\Scripts\python.exe -m core fetch "<URL or file path>"
```

**Profiles**

| Profile | Adapters | For |
|---|---|---|
| **LITE** | core + Naver Blog + YouTube + TikTok + web | Public content + free OCR (Google / NIM key) + free transcription (Groq key, no GPU needed). No personal login sessions — easy to share. |
| **FULL** | LITE + Threads + Facebook + Instagram + X | Needs browser login sessions (X: login cookies; Instagram: logged-in `aside` CLI by default, or explicit `--collector instaloader` session). Personal use. |

Python dependencies are listed in [requirements-lite.txt](requirements-lite.txt) and
[requirements-full.txt](requirements-full.txt), and the setup script installs them.
Configure API keys (OCR providers, `GROQ_API_KEY` for transcription, and so on) using
[.env.example](.env.example).

### Install separately

This table lists only what the setup script does not install. Install just what the features you use
need. Run the commands from the sipher folder; you do not have to activate the venv.

| Name | When you need it | How to install | Without it |
|---|---|---|---|
| **`ffmpeg`** (includes `ffprobe`) | High-quality YouTube video, Instagram reels served as separate video and audio, transcribing video or audio over 25 MB through Groq, measuring X media | Windows: `winget install --id Gyan.FFmpeg -e`<br>macOS: `brew install ffmpeg`<br>Debian/Ubuntu: `sudo apt install ffmpeg`<br>Others: [ffmpeg.org](https://ffmpeg.org/download.html) | YouTube gives one lower-quality file, or leaves video and audio as separate files. Those reels get no video file, and those transcriptions are skipped. X uses the declared size |
| **Google Chrome** | JS rendering of generic web pages, Threads, Facebook | [google.com/chrome](https://www.google.com/chrome/)<br>Playwright Chromium also works instead of Chrome (FULL setup installs it when Chrome is missing).<br>Windows: `.venv\Scripts\python.exe -m playwright install chromium`<br>macOS/Linux: `.venv/bin/python -m playwright install chromium` | Without either browser, generic web pages are read as static pages only, and Threads and Facebook cannot be collected |
| **Deno** (JS runtime for YouTube) | Choosing from every YouTube format ([yt-dlp guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS)) | Windows: `.venv\Scripts\python.exe -m pip install "yt-dlp[default,deno]"`<br>macOS/Linux: `.venv/bin/python -m pip install "yt-dlp[default,deno]"` | Some formats are missing, and some videos may fail to download |
| **`youtube-comment-downloader`** | The top YouTube comment | Windows: `.venv\Scripts\python.exe -m pip install youtube-comment-downloader`<br>macOS/Linux: `.venv/bin/python -m pip install youtube-comment-downloader` | Only the comment is missing, and `meta.comments_label` is `"fetch_failed"` |
| **Aside browser and the `aside` CLI** | Default Instagram collection, TikTok and Facebook `--collector aside` | Browser (macOS, Windows): [aside.com/download](https://aside.com/download)<br>CLI: install it from `Settings > Developers` in Aside, or use the command in the [official guide](https://docs.aside.com/help/developers)<br>Then log in to the sites you use it for (Instagram, TikTok, Facebook) in Aside | Instagram ends with an error; you can pass `--collector instaloader` yourself. Default TikTok and Facebook collection still works |
| **Instagram session file** | Instagram `--collector instaloader` (see Known Limitations below for the account risk). The package comes with FULL | Windows: `.venv\Scripts\python.exe -m instaloader --login <username> --sessionfile .sipher-auth/instagram-session`<br>macOS/Linux: `.venv/bin/python -m instaloader --login <username> --sessionfile .sipher-auth/instagram-session`<br>Then set `INSTAGRAM_SESSION_FILE=.sipher-auth/instagram-session` in `.env.local` | This collector cannot be used |
| **`browser_cookie3`** | Facebook `--auth-mode browser` (reads cookies from an installed browser) | Windows: `.venv\Scripts\python.exe -m pip install browser_cookie3`<br>macOS/Linux: `.venv/bin/python -m pip install browser_cookie3` | Only this login mode ends with an error; the other login modes still work |
| **Local speech-to-text tool** (Windows only) | Transcribing on your own PC instead of sending audio to Groq | sipher does not ship one. Prepare a folder with `.venv\Scripts\python.exe` and `transcribe.py`, and put its path in `WHISPER_TRANSCRIBE_DIR` in `.env.local`. `transcribe.py` must accept `<file> --lang <language or auto> --outdir <folder>` and write `<file name>.txt` (UTF-8) into that folder | Audio goes to Groq when `GROQ_API_KEY` is set; otherwise transcription is skipped |

### Login files

Platforms that need a login read the path of your cookie or session file from `.env.local`
(or an environment variable of the same name). Relative paths resolve from the sipher folder
where `.env.local` lives. Keep the files in `.sipher-auth/` inside that folder — git ignores
it, so the files are never committed or shipped. A command-line option (such as
`--profile-dir`) wins over these keys.

| Platform | Key | What goes there |
|---|---|---|
| X | `X_COOKIES_FILE` | Netscape-format cookie file exported from a browser logged in to x.com |
| Threads | `THREADS_COOKIES_FILE` | Cookie file for a logged-in session: the JSON written by `python -m adapters.threads.threads_scraper_v2 --login`, a cookie export from a browser extension (JSON), or a Netscape cookies.txt — sipher tells them apart by content. If unset, the older location `adapters/threads/threads_cookies.json` is still used |
| Facebook | `FACEBOOK_PROFILE_DIR` | Browser profile folder for the persistent login |
| Facebook | `FACEBOOK_COOKIES_FILE` | Netscape cookie file for the `cookies_txt` login. Without `--auth-mode`, sipher picks the mode automatically — the order is in `resolve_auth_mode()` in `adapters/facebook/auth.py` |
| Instagram (default) | `SIPHER_ASIDE_EXE` | Optional path to the `aside` CLI binary (defaults to `aside` on `PATH`). Requires Aside installed and logged in to Instagram |
| Instagram (opt-in) | `INSTAGRAM_SESSION_FILE` | Only needed when using `--collector instaloader` (default Instagram path uses `aside`). instaloader session file (`instaloader --login <user>` writes one) |

```bash
# .env.local
X_COOKIES_FILE=.sipher-auth/x_cookies.txt
THREADS_COOKIES_FILE=.sipher-auth/threads_cookies.json
FACEBOOK_PROFILE_DIR=.sipher-auth/facebook-profile
# Optional: custom Aside CLI path for Instagram (default), TikTok and Facebook (--collector aside)
# SIPHER_ASIDE_EXE=
# Only needed when explicitly passing --collector instaloader:
# INSTAGRAM_SESSION_FILE=.sipher-auth/instagram-session
```

X only serves a conversation to a logged-in session, so the X adapter needs its cookies:

```bash
python -m core fetch "https://x.com/someone/status/XXXX" --json
```

A login file is your login session — keep it in `.sipher-auth/` and never commit it. If
`X_COOKIES_FILE` is unset, points to a missing file, or the cookies have expired, the fetch
ends with an `AuthRequired` error. X downloads use `gallery-dl` (already installed with the
LITE profile); a system `ffprobe`, if present, measures the real size of downloaded media
(`meta.media_files[].size_source` is `probe`; without it, X's declared size is used and
`size_source` is `sidecar`).

---

## Language

The pipeline is **language-agnostic** and adapts to you automatically:

- **The first time OCR runs, sipher detects your OS locale** and stores it as `SIPHER_LANG`
  in `.env.local` — edit it anytime (e.g. `SIPHER_LANG=en`, `ja`, `ko`).
- Vision OCR follows this setting. Korean uses a Korean-tuned prompt; every
  other language gets a language-neutral one.
- Transcription detects the spoken language per file. To force one, set
  `SIPHER_TRANSCRIBE_LANG` (e.g. `SIPHER_TRANSCRIBE_LANG=en`).
- CLI help and `.env.example` are bilingual (English + Korean).

---

## Known Limitations

- **Instagram default `aside` CLI dependency**: The default Instagram collector requires the
  `aside` CLI to be installed and logged in to Instagram. In environments where `aside` is not
  installed or not logged in, pass `--collector instaloader` explicitly (with
  `INSTAGRAM_SESSION_FILE`; there is no automatic fallback).
- **Instagram `--collector instaloader` account lock/warning risk**: Using cookie/session
  authentication with `--collector instaloader` can be flagged by Instagram as automated
  activity, leading to account warnings, login blocks, or account locks — the maintainer has
  actually experienced account warnings/locks on this path. Upstream notes that *"restarting
  or reinstantiating Instaloader often within short time is prone to cause a 429"* (resulting
  in a *"temporary ban"*) and that Instagram may issue a *checkpoint challenge* when
  *"Instagram suspects authentication activity on your account"* ([Instaloader Troubleshooting](https://github.com/instaloader/instaloader/blob/master/docs/troubleshooting.rst), MIT).
- **Facebook URLs and size limits**: Reels are saved as two files, video and audio, and
  their comments are not collected. `fb.watch` and `fb.com` URLs are not accepted; use the
  `facebook.com` URL or the link copied from the post's Share menu (`/share/…`). Videos on `/videos/` and
  `/watch` that are served as separate video and audio segments (DASH) are not downloaded. Body
  text is limited to the first 5,000 characters and photos to 80 per post.
- **TikTok `403 Forbidden`**: The default `gallery-dl` path retries automatically on 403. If
  TikTok keeps refusing, the fetch ends with a `blocked` error; run it again later.
  `--collector aside` is available as an opt-in read-only alternative (no media download, self-tracked limit of 2
  requests per account per day KST).
- **YouTube comments**: If `youtube-comment-downloader` is missing ([Install separately](#install-separately)) or the lookup is refused,
  `meta.comments_label` is `"fetch_failed"`. The video, description and everything else are still
  returned.
- **Generic web `완전수집` (complete) label**: A login or consent screen longer than 200 characters that comes
  back shorter than the page's own text can be reported in the footer as `완전성: 완전수집`, and so can a page whose
  menus alone exceed 200 characters when its script fails silently. If the body is not what you
  expected, open the URL in a browser to check.
- **Multi-image OCR external judge latency**: When external free vision judges return HTTP
  errors (such as 410 or 503) or timeouts, multi-image posts (e.g. 8–9 images) can experience
  long delays or reach `OCR_POST_DEADLINE`. Pass `--no-ocr` when you only need body text and
  media downloads.

---

## Documentation

| Doc | Contents |
|---|---|
| [README.ko.md](README.ko.md) | Korean usage and setup guide |
| [adapters/README.md](adapters/README.md) | Adapter list & licensing |

---

## License

[MIT](LICENSE). Vendored and third-party components keep their own licenses —
see the `LICENSE` file's *Third-party components* section and
[adapters/README.md](adapters/README.md).

---

<sub>한국어 안내는 **[README.ko.md](README.ko.md)** 를 참고하세요.</sub>
