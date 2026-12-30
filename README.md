<!-- Language: English · [한국어](README.ko.md) -->

# Sipher

**From social posts and web articles to documents, images, and audio/video — siphon every source and format into one clean Markdown (`.md`) or JSON output.**<br>
**SNS 글부터 웹 페이지, 문서·이미지·음성·영상까지 — 흩어진 소스와 형식을 하나로 빨아들여, 정해진 Markdown(`.md`)과 JSON으로 내놓습니다.**

> **Current public release: v0.1.13**

Sipher is both a **multi-platform social & web reader** and a **unified converter that turns local documents, images (OCR), and audio/video into the same Markdown (`.md`)**. Whether you pass a URL or a local file, one command produces one consistent normalized structure with honest status labels. ([한국어 문서 전체 보기 →](README.ko.md))

- **Pillar 1 · Read social media & the web** — Threads, YouTube, Facebook, Instagram, TikTok, X, Naver Blog, and any generic web article: pass a URL and Sipher routes it to the right extractor for body text, author follow-ups, quotes, comments, media, and subtitles.
- **Pillar 2 · Turn documents, OCR, and media into Markdown (`.md`)** — Convert PDF, DOCX, PPTX, XLS, XLSX, CSV, IPYNB, MSG, ZIP, TXT, and MD files, read text inside images with a free vision-OCR ensemble, and transcribe audio/video into **the exact same schema and `.md` output** as Pillar 1.

**All AI enrichment (vision OCR, speech transcription) runs on free tiers and local
models — $0 in API costs on the default setup. Paid APIs are strictly opt-in.**<br>
**AI 보강(비전 OCR·음성 전사)까지 전부 무료 티어 + 로컬 모델로 — 기본 설정 기준
API 비용 $0. 유료 API는 직접 켜야만 동작하는 옵트인입니다.**

> **Sipher** = *siphon* (pull it in) + *(de)cipher* (turn it into clean text).
> Siphon any URL or file, decipher it into one consistent structure.

```bash
# Pillar 1: Social & web URLs
python -m core fetch "https://www.threads.net/@someone/post/XXXX" --out post.md

# Pillar 2: Local documents, images (OCR), and audio/video into the same Markdown (.md)
python -m core fetch ./report.pdf --out report.md
python -m core fetch ./slide.png --out slide.md
python -m core fetch ./meeting.m4a --out meeting.md
```

```
→ Different sources and formats, one output:
  readable Markdown (.md, default) or structured JSON (--json)
```

> **What changed in v0.1.13**
> - Shared 3-vendor plugin (Claude Code · Codex · Antigravity, zero hooks) with `SIPHER_HOME` (default `~/.sipher`) for shared config, locks, login files, Threads default cookie path, shared `.venv`, and clone-to-plugin migration docs.
> - Facebook single-visit collection with full comments/replies, shared concurrency lock, chunked `aside mcp` reel comment reading, and partial-chunk count reconciliation; Instagram HTTP 200 HTML warning detection; Markdown comment count & generic web shell-label fixes.
> - Full version history: [CHANGELOG.md](CHANGELOG.md)

---

## Why Sipher

Your source material is scattered everywhere. YouTube needs `yt-dlp`, TikTok needs `gallery-dl`, Threads needs a headless browser, Naver Blog needs a mobile API — and PDFs, slide decks, screenshots, and voice memos each send you to yet another converter or OCR tool.

Sipher replaces that sprawl with **one entry point and one output shape**:

- **One command, both worlds.** 7 social/blog platforms + a generic web fallback + local files (26 extensions across documents, plain text, images, and audio/video) all return the *same* normalized schema and Markdown (`.md`).
- **Deterministic-first, $0 AI by default.** Typed text and documents are parsed without an LLM (free). Text in images goes through a free vision-OCR ensemble. Audio and video go through local speech transcription with a free Groq fallback.
- **Honest by design.** Every result's `meta` is labeled with what actually happened (view with `--json`; failed or skipped steps appear in the Markdown footer) — `done`, `partial`, `fetch_failed`, `skipped_no_tool`, `skipped_no_provider`, `not_requested`. No silent failures, no faked "success".
- **A thin router, not a rewrite.** Sipher wraps battle-tested open-source tools and first-party adapters behind one contract instead of reinventing scraping or document parsing.

---

## 1. Read posts across social media and the web

Give Sipher any URL and it classifies the host in code and delegates to the matching adapter. Any `http(s)` URL outside the 7 platforms falls back to the generic web article adapter.

| Source | What you get |
|---|---|
| **Threads** | Post body plus root-author follow-ups and full rich-text cards by default. Root-author follow-ups are returned in the author's posting-time order when source timestamps are available. Continuation resolution reports stderr progress and returns an honest `partial` result after its 45-second budget; it follows up to 8 pages per fetch. Use `--all-comments` for visible replies (this skips the search for further follow-ups), `--auto` for conditional deep crawl, or `--deep` to crawl the reply tree (up to 100 pages by default; change it with `--max-pages`). |
| **YouTube** | Description, chapters, metadata, video, subtitle files, `--from-start` (live from the beginning). Korean or English subtitles are also returned as text when the video has them (change the languages with `--sub-langs`; `--no-transcribe` turns this off). The top comment is included when `youtube-comment-downloader` is installed, and choosing from every format needs Deno and `ffmpeg` ([Install separately](#install-separately)). Live-chat replay has its own command: `python -m adapters.youtube.cli fetch <URL> --with-chat --media-dir DIR`. |
| **Facebook** | Body, **full-size photos** (opens the photo page of each picture shown in the post), video, and **comments/replies on regular posts and the reel comment panel** (with default `--smart` ON and no `--limit`, switches sort to `All comments`, clicks `View more comments`, and expands collapsed replies until nothing new appears; pass `--limit N` to cap count — on reels, `--limit` counts top-level comments only and skips replies, including replies already visible on screen; `meta.comments_label` and `meta.comment_collection_mode` report what happened). For pictures folded behind `+N`, add `--deep`: it also opens the photo-set page, which can bring in album photos from outside the post. Accepts posts (`/posts/`, `permalink.php`), group posts (`/groups/<group>/permalink/<number>`), photos, videos (`/videos/`, `/watch`), reels (`/reel/<number>`) and share links (`/share/…`). Enriches images, video, and comments in a single page visit, stops immediately on login, captcha, account-warning, or restriction screens, and shares a concurrency lock (`facebook-aside.lock`) with `--collector aside` so runs execute one at a time. `meta.post_kind` (`reel`, `video` or `post`, decided from the final redirected URL when it is a reel/video, otherwise from the input URL) and `meta.post_video_count` (videos inside the post itself; `null` when unknown) tell a photo post from a video post — `meta.video_count` still counts every video the page loaded, including recommended ones. Reels download as the video track (the highest quality among the tracks the page loaded) plus its audio track, as separate files. **Opt-in path (`--collector aside`)**: only when you pass it, reads one post, reel, video or photo URL through an Aside browser logged in to Facebook, without a cookie file (no profiles or timelines). It gets original-size photos (including those behind `+N`) and video. For regular posts, videos, and photos it reads the first comment already present in the initial page data; for reels (`/reel/<number>`, `/reels/<number>`), it opens the delayed comment panel in a single persistent `aside mcp` tab (waiting up to 15s for render signals), switches sort, clicks `View more comments` (15s wait per click, spinner grace, 1 retry if the button remains), and expands replies when no `--limit` is set using 16 KiB chunked transfer (with a finite `--limit`, it counts top-level comments only, skips replies including those already visible on screen, and does not expand collapsed reply threads; `meta.comment_collection_mode: "reel_panel"`; `meta.comments_label`: `collected` when complete, `partial` when more buttons, collapsed replies, panel shortfall, `stopped_no_growth`, chunk interruption, or `--limit` applies, `none` when empty is confirmed, and `fetch_failed` when the panel never becomes ready or fails). On a partial chunk failure it still preserves the comments received so far as `partial`, recomputes `top_level_count` and `expanded_reply_count` from the received list, and sets DOM-only `collapsed_reply_threads` to `null`. It runs one at a time, at least 60 seconds apart and at most 10 posts per hour, stays 20–40 seconds on each post (comment reading time is included, never double-added; 6–12 seconds per photo), and stops at once on a login, warning or block screen. Requires the `aside` CLI ([Install separately](#install-separately)). |
| **Instagram** | Caption, first comment, original photos/reels, metadata. **Default path (`--collector aside`)**: read-only collection via your logged-in Aside browser with cookie-free 1x original media download (DASH video+audio merged losslessly via `ffmpeg`, no re-encoding). Accepts one `https://` post (`/p/`) or reel (`/reel/`, `/reels/`) URL at a time; the adapter enforces a 1-at-a-time lock, at least 15 seconds between posts, and at most 10 posts per hour (reporting next retry time on limit without queuing or cookie fallback) and stops immediately on any warning, login wall, or block. Requires the `aside` CLI (`SIPHER_ASIDE_EXE` env var when set, else `PATH` or `~/.aside/cli/aside.exe`) and an Instagram login in Aside ([Install separately](#install-separately)). **Explicit cookie path (`--collector instaloader`)**: when `aside` is not installed or not logged in, pass `--collector instaloader` explicitly (opt-in only, no automatic fallback). **Account risk warning**: Instagram may treat cookie/session requests as automated activity, which can lead to account warnings, login blocks, or locks (see [Instaloader Troubleshooting](https://github.com/instaloader/instaloader/blob/master/docs/troubleshooting.rst) on 429 temporary bans and checkpoint challenges). If an account warning (`feedback_required`, spam, 429, checkpoint, forced login) occurs, sipher writes `.sipher-auth/instagram-account-warning.lock` and blocks session requests until you delete that file. |
| **TikTok** | Caption, stats, metadata and the video; for photo posts, every photo plus the sound. Accepts post URLs and share short links (`vm.tiktok.com`, `vt.tiktok.com`, `tiktok.com/t/…`). Comments are not collected. `--collector aside` is an opt-in, read-only collection of the caption and the comments visible on the page (up to 20) through your Aside browser (no media download; takes a full post URL, not a short link): it needs the `aside` CLI (`SIPHER_ASIDE_EXE` env var when set, else `PATH` or `~/.aside/cli/aside.exe`) and a browser already logged in to TikTok ([Install separately](#install-separately)). It stops on login, captcha or account-warning screens. |
| **X** | Post body, the author's own follow-up posts (`author_thread[]`), quoted posts (`quoted[]` — a quoted article comes with its title, cover and images), the author's replies and other users' replies (`comments[]`, each tagged `kind`), and original-resolution photos and video. Posting times come as `created_at_utc` (ISO 8601 UTC, `null` when unknown), and every `media_files[]` entry carries an `origin` (`self`, `quoted:<id>`, `comment:<id>`) so quoted or reply images are not read as the post's own. **X login cookies required** (`X_COOKIES_FILE`, see "Login files" below) — without them you get an explicit `AuthRequired` error, never an empty success. `--max-replies N` (default 100) caps other users' replies only. |
| **Naver Blog** | Body and metadata of one post, plus images at the largest size Naver serves (up to 966 px wide for in-body photos, originals for attachments and banners). Comments are not collected. For a whole blog, use `python -m adapters.naver_blog.cli scrape <blog ID>`. (Standard library only — no third-party deps; uses `core.media_io` for downloads.) |
| **Any web article** | Generic fallback for any `http(s)` URL outside the 7 platforms. Two-tier: fast static fetch → JS rendering when the page is an SSR shell (needs Google Chrome; [Install separately](#install-separately)). Follows next-page links within the same site for up to 3 pages (`--max-pages` 1–10; populates `pages[]` and `items[]`). Built-in SSRF defense. Menus and footers marked up with `nav`/`header`/`footer`/`aside` are left out of the body (`nav` everywhere, the other three outside `main`/`article`). A failed or blocked fetch (challenge page, error status) saves nothing and exits with code 1. |

### Social collection details

#### Image-first posts: background music is not a transcript

Photo posts, card-news and carousels on Instagram, Facebook and TikTok often carry background music. Sipher does not transcribe it: `transcript` stays `null`, `meta.transcript_label` is `skipped_ambient_audio`, and the audio files are listed in `meta.ambient_audio_paths`. These platforms also get `meta.content_primary` (`visual`, `mixed`, `spoken`, or `null` when the media count is unknown); only `visual` posts skip transcription.

#### Threads progress, posting time, root-author order, and restricted posts

- **Progress and `partial` results**: Threads progress events are emitted as JSON Lines on **stderr**; stdout stays the final Markdown or JSON result. A result with `meta.author_thread.resolution.status == "partial"` is not a fetch failure: the root post and collected author follow-ups are valid, while `partial_reason` and `unresolved_candidates` explain what remained unresolved before the continuation time budget. During a `--deep` crawl, a human-readable progress bar is also written to stderr alongside the JSON Lines. Python callers can pass `progress=callback` to `core.fetch()` or `adapters.threads.fetch()` to receive the same lifecycle event dictionaries directly.
- **Posting time**: Each post's original posting time is carried as `created_at_utc` (ISO 8601 UTC, e.g. `2025-08-28T03:12:45+00:00`) in the root `meta`, in every `author_thread[]` item and in every comment. It is `null` when the source gives no time — it is never filled with `fetched_at`, which is the time sipher collected the page.
- **Root-author order**: `author_thread[]` preserves the root author's posting-time order rather than the order in which GraphQL or continuation requests discovered the posts. If two posts have the same source time, or a source time is unavailable, their original discovery order is retained. This ordering does not reconstruct the full nested reply tree; `comments[]` remains unsorted.
- **Restricted Threads posts**: For some Threads posts a logged-out browser gets "This content isn't available to everyone" instead of the post. In the default and `--auto` modes sipher recognises that page and stops with `root_not_found: content_restricted` (progress event `collection_failed`, `reason: content_restricted`) instead of a generic "root post not found". Set a cookie file (`THREADS_COOKIES_FILE`, created with `python -m adapters.threads.threads_scraper_v2 --login` — see "Login files" below) and fetch again. The restriction can also be regional or audience-based, so a login is not guaranteed to open it.

#### When part of a fetch fails

A failure in one step does not discard what was already collected:

- **YouTube** — if the media folder cannot be created, the title, description and chapters are still returned and `meta.video_label` (and `meta.chat_label` when chat was requested) is `download_failed`.
- **TikTok** — when gallery-dl returns no metadata, the error keeps its original sentence and adds the cause gallery-dl reported: `: <kind> — <explanation> (gallery-dl: <evidence line>)`. `kind` is one of `content_restricted` (login needed or limited audience), `region_locked`, `not_found` (missing or deleted), `rate_limited` (HTTP 429 — try again later), `blocked` (access refused, HTTP 403 — try again later), `challenge` (TikTok's bot check was not passed — may be temporary, worth retrying) or `unknown` (gallery-dl left no known cause).

---

## 2. Turn documents, images (OCR), and audio/video into the same Markdown (`.md`)

Pass a **local file path** where a URL would go. Sipher checks for an existing local file first, tags it `platform: "local"`, and runs document conversion, vision OCR, or speech transcription so it comes out in **the exact same normalized schema and Markdown (`.md`) as Pillar 1**. Vision OCR and speech transcription also run through the same pipeline on media downloaded from social posts.

### Supported local file formats (26 extensions)

| Category (`meta.file_type`) | Extensions | How it is processed | Default run (`--smart` ON) |
|---|---|---|---|
| **Documents** (`document`, 9) | `.pdf`, `.docx`, `.pptx`, `.xls`, `.xlsx`, `.csv`, `.ipynb`, `.msg`, `.zip` | Deterministic **MarkItDown** conversion (0 LLM calls) into `body_text`. `.ipynb` converts notebook cells, `.msg` extracts Outlook headers and body, and `.zip` recursively converts contained files into one Markdown document | Converted automatically. Records `meta.conversion: "markitdown"` and `meta.conversion_label` (`done`, `failed`, or `skipped_no_tool`) |
| **Plain text** (`text`, 2) | `.txt`, `.md` | Read directly as UTF-8 into `body_text` | Read automatically |
| **Images** (`image`, 6) | `.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`, `.bmp` | **Free vision-OCR ensemble** (writer → judge correction) extracts text into `ocr_text[]` | OCR attempted automatically (degrades honestly to `meta.ocr_label: "skipped_no_provider"` without keys/rosters). `--no-smart` or `--no-ocr` turns it off (`not_requested`) |
| **Audio** (`audio`, 5) | `.mp3`, `.m4a`, `.wav`, `.aac`, `.ogg` | **Local transcription first → free Groq fallback** into `transcript` | Transcribed automatically (even with `--no-smart`; pass `--no-transcribe` to turn it off) |
| **Video** (`video`, 4) | `.mp4`, `.mov`, `.mkv`, `.webm` | Audio-track probe, then **local transcription first → free Groq fallback** into `transcript` (requires `ffmpeg`) | Transcribed automatically (even with `--no-smart`; pass `--no-transcribe` to turn it off) |

- **Unsupported inputs**: Extensions outside the 26 above (including `.epub`, which has no converter in MarkItDown 0.0.2) and directory paths are rejected honestly with `ValueError`.
- **Pictures inside documents & scanned PDFs**: MarkItDown extracts document text structure; it does not run OCR on embedded images or scanned image-only PDFs. Export those pages as images (`.png`, `.jpg`, etc.) to run vision OCR on them.
- **When MarkItDown is unavailable or fails**: Sipher does not crash; it degrades honestly with `body_text: null` and `meta.conversion_label: "skipped_no_tool"` (or `"failed"` plus `meta.conversion_error` on a parser error).

```bash
# Convert documents, notebooks, and archives to Markdown (.md)
python -m core fetch ./proposal.pdf --out proposal.md
python -m core fetch ./slides.pptx --out slides.md
python -m core fetch ./analysis.ipynb --out analysis.md
python -m core fetch ./bundle.zip --out bundle.md

# Extract text from screenshots or scans (default --smart ON attempts OCR automatically)
python -m core fetch ./receipt.png --out receipt.md

# Disable OCR to inspect metadata only, or opt in under --no-smart
python -m core fetch ./receipt.png --no-ocr --json
python -m core fetch ./receipt.png --no-smart --ocr --out receipt.md

# Transcribe local audio/video into Markdown (.md)
python -m core fetch ./interview.mp4 --out interview.md
```

### Smart extraction (default ON) & enrichment overrides

- `--smart` (default ON) / `--no-smart` — by default, `fetch` downloads media and runs OCR, transcription, and first-comment collection where supported. Pass `--no-smart` to disable automatic enrichment and opt in with `--download`, `--ocr`, and `--transcribe`.
  - **Local image files**: default runs (`--smart` ON) attempt OCR automatically. Passing `--no-smart` or `--no-ocr` skips OCR with `meta.ocr_label: "not_requested"`; pass `--no-smart --ocr` to enable OCR explicitly.
  - **Local audio/video files**: transcribed even with `--no-smart`; pass `--no-transcribe` to turn that off.
- `--ocr` / `--no-ocr` — force image OCR on or off. A single configured writer produces a candidate and a configured judge corrects it against the image (no NIM key → a Google entry in your judge roster is used); see "The free AI stack" below.
- `--transcribe` / `--no-transcribe` — force audio/video transcription on or off. Local transcription first; if it's missing or fails, **auto-falls back to free Groq transcription** — a machine with no GPU can still transcribe with a Groq key and `ffmpeg`. The audio is sent to Groq in that case.

### OCR failures & time limits: `meta.ocr_errors`

When OCR fails on one or more images, `meta.ocr_errors` lists each failed image: `media_path`, a `reason`, and `attempts` — one `{provider, reason}` entry per failed provider call (writers and judges, including the paid fallback if it was tried). The key is absent when no image failed. `reason` is one of `timeout`, `http_5xx`, `http_4xx`, `bad_json`, `bad_response`, `network`, `rate_limited`, `quota_exhausted`, `empty_response`, `writer_failed`, `judge_failed`, `file_missing`, `deadline`, `unexpected`, `other`. `meta.ocr_label` is `done` only when every downloaded image succeeded — even if the adapter declared fewer images than it actually downloaded.

Three rules keep slow or rate-limited providers from stalling a run:

- **Repeated timeouts** — if the same provider and model time out twice in a row on one item, it is skipped for the rest of that item. In a failed image's `attempts`, the skip appears as `reason: "timeout_skipped"`. The next item starts fresh.
- **Post deadline** — `OCR_POST_DEADLINE` (default 900 seconds, `0` = no deadline) caps the OCR of one item. Once it passes, no provider is called again; a call already in flight is allowed to finish. Images cut off by the deadline are listed with `reason: "deadline"`, and `meta.ocr_label` is `partial` or `failed`.
- **Wait budget & paid-fallback prompt** — waiting out a rate-limit cool-down is capped by `OCR_MAX_TOTAL_WAIT` (default 600 s) **per item**. When every configured free writer is exhausted, an interactive terminal is asked once, `[y/N/always]`, whether to use the paid fallback (`y` = this run only, `always` = save to `.env.local`, no answer within 60 s = "no", not repeated in the same process).

### Transcription results: labels, errors, quality

`meta.transcript_label` tells you what happened to the audio, so an empty transcript is never ambiguous. Besides `done`, `partial`, `failed` and the skip labels:

- `none` — there is no audio or video to transcribe.
- `not_downloaded` — the post has a video, but its file could not be downloaded.
- `no_audio` — every video that was downloaded has no audio track. Nothing is sent to a transcriber, and the file paths are listed in `meta.no_audio_paths`. If only some videos are silent that way, they are left out of the count and the label comes from the rest.
- `no_speech` — the audio track exists and transcription succeeded, but no speech was left. `transcript` is `""` (not `null`).
- `not_requested` — the step was switched off (`--no-transcribe`, or `transcribe=False` from Python), so it was not attempted. `meta.ocr_label` uses `not_requested` the same way (`--no-ocr`, or `--no-smart` on local images). An adapter's own label for that key (for example YouTube's) is left as it is.

When a file fails, `meta.transcript_errors` lists it: `media_path`, a `reason`, and `attempts` — one `{backend, reason}` entry per backend that was tried (`local`, then `groq`). The key is absent when nothing failed. `reason` is one of `no_audio_stream`, `app_blocked`, `decode_failed`, `timeout`, `upload_unavailable`, `rate_limited`, `auth`, `network`, `http_5xx`, `bad_response`, `missing_file`, `unexpected`, `other`.

`meta.transcript_quality` has one entry per file that was transcribed successfully: `media_path`, `backend`, `no_speech`, `dropped` (how many segments were removed) and `segments`. When Groq returns per-segment signals (`no_speech_prob`, `avg_logprob`, `compression_ratio`), segments that the signals mark as non-speech are removed from the text, and they stay in `segments` with `dropped: true` and their text so you can restore one. Phrases that are often transcribed by mistake during silence (Korean for "thank you" and "see you in the next video") are removed the same way when the signals support it, with `drop_reason: "hallucination_phrase"`. If the response has no usable signals, nothing is removed and `segments` is `null`. The local backend has no per-segment signals; when its `.srt` is present it only removes repeat bursts (the same text in 3+ segments averaging under 0.2 s each — the first one is kept) and lists every segment in `segments`, removed ones with `drop_reason: "repeat_burst"`. If the `.srt` is missing or malformed, nothing is removed and `segments` is `null`. A file whose text comes back empty counts as `no_speech`.

---

## The free AI stack — $0 by default

Sipher's AI enrichment is designed to run **end-to-end without a paid key**. It buys reliability by stacking *free providers* (a multi-provider ladder), not by adding a credit card.

| Stage | How it runs | Cost |
|---|---|---|
| Body, comments & local documents | Deterministic parsing (MarkItDown & adapter parsers) — no LLM | Free |
| Image OCR | **Writer/judge roster**, configured in `.env.local` (`OCR_CANDIDATES`/`OCR_JUDGES`, `provider:model` lists — no roster is built into the code). The first healthy writer produces one candidate; the first healthy judge inspects the image and corrects it — no unjudged result, no majority vote. Two providers are supported, `google` (Google AI Studio) and `nim` (NVIDIA NIM); OCR runs once an API key and both lists are set (see `.env.example`) | Free tier |
| Audio/video transcription | **Local first**: local speech-to-text tool ([Install separately](#install-separately)) → **free fallback**: Groq free-tier transcription (auto-fallback across free-tier buckets on quota). Video gets its audio extracted via `ffmpeg` before upload, so `ffmpeg` is required, and the extracted audio must be 25 MB or smaller | Local / free tier |
| Paid fallback | Considered only after every configured free writer is exhausted; set `OCR_PAID_FALLBACK`, `ANTHROPIC_API_KEY` and the model env var (required, no built-in default; see `.env.example`) to opt in. The result still passes through `OCR_JUDGES` | Opt-in |

- When a free quota runs out, sipher leaves an **honest skip/degrade label** instead of silently charging you.
- The NVIDIA NIM key is free at [build.nvidia.com](https://build.nvidia.com), no card required.

---

## Output shape

One normalized schema, whether the input is a social post, a web article, or a local document, image, or recording:

```json
{
  "source": "...",
  "platform": "threads | youtube | facebook | instagram | tiktok | naver_blog | x | web | local",
  "body_text": "...",
  "comments": [ { "author": "...", "text": "...", "likes": 0 } ],
  "ocr_text": [ { "media_path": "...", "text": "..." } ],
  "transcript": "... or null",
  "media_paths": [ "media/..." ],
  "meta": { "...": "honest labels + platform/file metadata" }
}
```

Some platforms add keys to this shape: Threads and X return `author_thread[]` (the author's own follow-up posts), and X also returns `quoted[]` (quoted posts). Generic web pages add `pages[]` (body text per page) and `items[]` (entries found in lists). Comment like counts are in `votes` for YouTube and in `likes_count` for the default Instagram path. X's `meta.media_files` describes downloaded files, including their measured `width`/`height` when available. Local files (`platform: "local"`) include `meta.file_type`, `meta.size_bytes`, and (for documents) `meta.conversion` and `meta.conversion_label`.

Human-readable **Markdown** (stdout) is the default; add `--json` for the machine shape, or `--out FILE` to write to disk (when writing Markdown with `--out`, media paths are written relative to the output file). Markdown carries the body (including converted documents and later web pages), author follow-ups (`author_thread[]`), quoted posts (`quoted[]`), list entries (`items[]`), comments, media paths, OCR text and transcript; its footer names steps that failed or were skipped. Use `--json` for the full structure, including every `meta` label.

---

## Built on — sources & credits

This is what "wraps battle-tested tools" actually means. Here is what runs underneath for every source and format — and what the author wrote from scratch vs. open source:

| Area | Based on | Home-grown / modified |
|---|---|---|
| **Threads** | fork of [vdite/threads-scraper](https://github.com/vdite/threads-scraper) (MIT) | 3 modifications in [our fork](https://github.com/stepbyjason-lab/threads-scraper): media extraction & download, target-thread scoping (drops recommended-feed noise), fast/deep tiered dispatcher. Sipher adds rich-text preservation, root-author continuation progress, and honest partial results; full discussion crawling is opt-in. |
| **YouTube** | [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense) | Thin wrapper — only the `--from-start` / live-chat-replay wiring and normalization are ours |
| **Facebook** | **Written by the author** | Full-size photo recovery, `--deep` photo-set expansion, reel video and audio, full post & reel comments/replies (`--limit` optional), single-visit enrichment & shared concurrency lock, opt-in `--collector aside` path (chunked `aside mcp` reel comment reader) |
| **Instagram** | Aside browser CLI (default, read-only) / [instaloader](https://github.com/instaloader/instaloader) (MIT, opt-in via `--collector instaloader`) | Read-only Aside collection + cookie-free 1x original media download (lossless `ffmpeg` DASH merge) + self-enforced rate/lock limits; explicit `instaloader` cookie path with honest access-label & warning-lock layer |
| **TikTok** | [gallery-dl](https://github.com/mikf/gallery-dl) (GPL-2.0) | Called across a subprocess boundary (no code linkage); opt-in `--collector aside` path is ours |
| **X** | [gallery-dl](https://github.com/mikf/gallery-dl) (GPL-2.0) | Called across a subprocess boundary, same as TikTok. Splitting the conversation into body / author thread / quoted posts / replies, the reply cap and the cookie-error handling are ours |
| **Naver Blog** | **Written by the author** | Standard library only (no third-party deps; uses shared `core.media_io` for downloads) — mobile API + images at the largest size Naver serves |
| **Generic web** | [fivetaku/insane-search](https://github.com/fivetaku/insane-search) engine (MIT, vendored) | Tier 1 (WAF grid, SSRF defense) is the engine, with its output encoding, yt-dlp call and challenge-page check (`validators.py`) changed. Tier 2 JS-render, auto-escalation and multi-page collection are ours |
| **Local documents** | [microsoft/markitdown](https://github.com/microsoft/markitdown) (MIT, pip) | Lazy-import wrapper, 9-format document routing, and honest `conversion_label` degradation |
| **Vision OCR & transcription** | **Written by the author** | Free writer→judge OCR ensemble and deadline/timeout controls, local→Groq transcription ladder and quality filters, honest labels, and unified Markdown renderer |

Vendored code is tracked with a `_SOURCE.md` (upstream, commit SHA, modification log) and the original `LICENSE` in each adapter folder — details in [adapters/README.md](adapters/README.md).

---

## Quick start

Requires Python 3.10 or later.

```bash
git clone https://github.com/stepbyjason-lab/sipher.git sipher
cd sipher

# LITE (default) or FULL profile — creates a venv and installs deps
bash scripts/setup.sh lite       # bash (Git Bash on Windows)
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Profile lite  # Windows PowerShell

# Run (URL or local file path)
.venv/bin/python -m core fetch "<URL or file path>"
# Windows: .venv\Scripts\python.exe -m core fetch "<URL or file path>"
```

**Profiles**

| Profile | Included | For |
|---|---|---|
| **LITE** | core (local documents, OCR, transcription, Markdown renderer) + Naver Blog + YouTube + TikTok + generic web | Local document/image/media conversion + public social/web + free OCR (Google / NIM key) + free transcription (Groq key, no GPU needed). No personal login sessions — easy to share. |
| **FULL** | LITE + Threads + Facebook + Instagram + X | Needs browser login sessions (X: login cookies; Instagram: logged-in `aside` CLI by default, or explicit `--collector instaloader` session). Personal use. |

Python dependencies are listed in [requirements-lite.txt](requirements-lite.txt) and [requirements-full.txt](requirements-full.txt), and the setup script installs them.
Configure API keys (OCR providers, `GROQ_API_KEY` for transcription, and so on) using [.env.example](.env.example).

### Install separately

This table lists only what the setup script does not install. Install just what the features you use need; you do not have to activate the venv.

**Which Python to use:** Plugin users use `~/.sipher/.venv` (or `$SIPHER_HOME/.venv` when `SIPHER_HOME` is set), and repository-clone users use `<repo>/.venv`. Commands below show `.venv\Scripts\python.exe` / `.venv/bin/python` — substitute your shared venv path when running from a plugin.

| Name | When you need it | How to install | Without it |
|---|---|---|---|
| **`ffmpeg`** (includes `ffprobe`) | High-quality YouTube video, Instagram reels served as separate video and audio, transcribing video, or audio over 25 MB, through Groq, measuring X media | Windows: `winget install --id Gyan.FFmpeg -e`<br>macOS: `brew install ffmpeg`<br>Debian/Ubuntu: `sudo apt install ffmpeg`<br>Others: [ffmpeg.org](https://ffmpeg.org/download.html) | YouTube gives one lower-quality file, or leaves video and audio as separate files. Those reels get no video file, and those transcriptions are skipped. X uses the declared size |
| **Google Chrome** | JS rendering of generic web pages, Threads, Facebook | [google.com/chrome](https://www.google.com/chrome/)<br>For Threads and Facebook alone, Playwright Chromium also works (FULL setup installs it when Chrome is missing).<br>Windows: `.venv\Scripts\python.exe -m playwright install chromium`<br>macOS/Linux: `.venv/bin/python -m playwright install chromium` | Generic web pages are read as static pages only. Threads and Facebook cannot be collected if Chromium is missing too |
| **Deno** (JS runtime for YouTube) | Choosing from every YouTube format ([yt-dlp guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS)) | Windows: `.venv\Scripts\python.exe -m pip install "yt-dlp[default,deno]"`<br>macOS/Linux: `.venv/bin/python -m pip install "yt-dlp[default,deno]"` | Some formats are missing, and some videos may fail to download |
| **`youtube-comment-downloader`** | The top YouTube comment | Windows: `.venv\Scripts\python.exe -m pip install youtube-comment-downloader`<br>macOS/Linux: `.venv/bin/python -m pip install youtube-comment-downloader` | Only the comment is missing, and `meta.comments_label` is `"fetch_failed"` |
| **Aside browser and the `aside` CLI** | Default Instagram collection, TikTok and Facebook `--collector aside` | Browser (macOS, Windows): [aside.com/download](https://aside.com/download)<br>CLI: install it from `Settings > Developers` in Aside, or use the command in the [official guide](https://docs.aside.com/help/developers)<br>Then log in to the sites you use it for (Instagram, TikTok, Facebook) in Aside | Instagram ends with an error; you can pass `--collector instaloader` yourself. Default TikTok and Facebook collection still works |
| **Instagram session file** | Instagram `--collector instaloader` (see Known Limitations below for the account risk). The package comes with FULL | Windows (PowerShell): `$SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }; New-Item -ItemType Directory -Force -Path "$SipherHome\.sipher-auth" \| Out-Null; .venv\Scripts\python.exe -m instaloader --login <username> --sessionfile "$SipherHome\.sipher-auth\instagram-session"`<br>macOS/Linux (Bash): `SIPHER_AUTH="${SIPHER_HOME:-$HOME/.sipher}/.sipher-auth"; mkdir -p "$SIPHER_AUTH" && .venv/bin/python -m instaloader --login <username> --sessionfile "$SIPHER_AUTH/instagram-session"`<br>Then add `INSTAGRAM_SESSION_FILE=.sipher-auth/instagram-session` to `~/.sipher/.env.local` (or `$SIPHER_HOME/.env.local` when `SIPHER_HOME` is set). If you keep using an existing repo-root `.env.local` (with `SIPHER_HOME` unset), relative paths resolve from that repo folder instead, so save the session file there or use an absolute path | This collector cannot be used |
| **`browser_cookie3`** | Facebook `--auth-mode browser` (reads cookies from an installed browser) | Windows: `.venv\Scripts\python.exe -m pip install browser_cookie3`<br>macOS/Linux: `.venv/bin/python -m pip install browser_cookie3` | Only this login mode ends with an error; the other login modes still work |
| **Local speech-to-text tool** (Windows only) | Transcribing on your own PC instead of sending audio to Groq | sipher does not ship one. Prepare a folder with `.venv\Scripts\python.exe` and `transcribe.py`, and put its path in `WHISPER_TRANSCRIBE_DIR` in `.env.local`. `transcribe.py` must accept `<file> --lang <language or auto> --outdir <folder>` and write `<file name>.txt` (UTF-8) into that folder | Audio goes to Groq when `GROQ_API_KEY` is set; otherwise transcription is skipped |

### AI agent plugin install, update, and verify (Claude Code · Codex · Antigravity)

This single repository works as a shared plugin for all three agents (provides `skills/sipher/SKILL.md` only, with zero automatic hooks).

| Agent | Install | Update | Verify |
|---|---|---|---|
| **Claude Code** | `claude plugin marketplace add stepbyjason-lab/sipher`<br>`claude plugin install sipher@sipher` | `claude plugin marketplace update sipher`<br>`claude plugin update sipher@sipher` | `claude plugin list` |
| **Codex** | `codex plugin marketplace add stepbyjason-lab/sipher`<br>`codex plugin add sipher@sipher` | `codex plugin marketplace upgrade sipher` (Git marketplace)<br>`codex plugin add sipher@sipher` | `codex plugin list --json` |
| **Antigravity** | `agy plugin install https://github.com/stepbyjason-lab/sipher`<br>(or `git clone https://github.com/stepbyjason-lab/sipher.git ~/.gemini/config/plugins/sipher`) | `git -C ~/.gemini/config/plugins/sipher pull --ff-only` (clone) or re-run `agy plugin install` | `agy plugin list --json` |

- **Shared config and locks across updates (`SIPHER_HOME`, default `~/.sipher`)**: Claude Code and Codex create a new `<version>/` cache directory on every plugin upgrade. Sipher stores `.env.local` and `.sipher-auth/` under `SIPHER_HOME` (default `~/.sipher`) so settings, login files, concurrency locks (`facebook-aside.lock`, `instagram-aside.lock`), and account-warning locks (`instagram-account-warning.lock`) persist across updates and stay shared across all three agents.
- **Python dependencies on first install and after updates**: create a shared virtualenv outside the plugin cache (`SIPHER_HOME/.venv`, default `~/.sipher/.venv`) once and reuse it across plugin upgrades. Run from `<plugin-root>` (omitting `--venv-dir` / `-VenvDir` uses `$SIPHER_HOME/.venv` if `SIPHER_HOME` is set, else `.venv`):
  ```bash
  # macOS / Linux / Git Bash (use full instead of lite for Threads/Facebook/Instagram/X)
  bash "<plugin-root>/scripts/setup.sh" lite --venv-dir "${SIPHER_HOME:-$HOME/.sipher}/.venv"
  ```
  ```powershell
  # Windows PowerShell (use -Profile full for all platforms)
  $SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }
  powershell -ExecutionPolicy Bypass -File "<plugin-root>\scripts\setup.ps1" -Profile lite -VenvDir "$SipherHome\.venv"
  ```
- **When a dependency is missing**: if Python raises `ModuleNotFoundError`, the CLI prints the exact setup command and exits with code 1. Run `setup.sh` / `setup.ps1` above (or `pip install -r requirements-lite.txt` / `requirements-full.txt`) into your shared venv and retry.

### Moving from a legacy clone to a plugin

If you previously ran Sipher from a git clone, copy your existing settings and login files into `SIPHER_HOME` (default `~/.sipher`) **without overwriting any existing files**:

1. `.env.local`
2. Everything inside `.sipher-auth/` (including nested folders and `instagram-account-warning.lock`)
3. Legacy `adapters/threads/threads_cookies.json` → `~/.sipher/.sipher-auth/threads_cookies.json`

**Windows (PowerShell)**

```powershell
$OldDir = "<path-to-old-sipher>"   # e.g. "$HOME\sipher"
$SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }
$TargetAuth = Join-Path $SipherHome ".sipher-auth"
New-Item -ItemType Directory -Force -Path $TargetAuth | Out-Null

# 1) .env.local
$envSrc = Join-Path $OldDir ".env.local"
$envDst = Join-Path $SipherHome ".env.local"
if ((Test-Path -LiteralPath $envSrc -PathType Leaf) -and -not (Test-Path -LiteralPath $envDst)) {
    Copy-Item -LiteralPath $envSrc -Destination $envDst
}

# 2) .sipher-auth/ (all nested files, including instagram-account-warning.lock)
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

# 3) Legacy adapters/threads/threads_cookies.json -> ~/.sipher/.sipher-auth/threads_cookies.json
$thSrc = Join-Path $OldDir "adapters\threads\threads_cookies.json"
$thDst = Join-Path $TargetAuth "threads_cookies.json"
if ((Test-Path -LiteralPath $thSrc -PathType Leaf) -and -not (Test-Path -LiteralPath $thDst)) {
    Copy-Item -LiteralPath $thSrc -Destination $thDst
}
```

**macOS / Linux (Bash)**

```bash
OLD_DIR="<path-to-old-sipher>"   # e.g. "$HOME/sipher"
SIPHER_HOME_DIR="${SIPHER_HOME:-$HOME/.sipher}"
TARGET_AUTH="$SIPHER_HOME_DIR/.sipher-auth"
mkdir -p "$TARGET_AUTH"

# 1) .env.local
if [ -f "$OLD_DIR/.env.local" ] && [ ! -e "$SIPHER_HOME_DIR/.env.local" ]; then
    cp -p "$OLD_DIR/.env.local" "$SIPHER_HOME_DIR/.env.local"
fi

# 2) .sipher-auth/ (all nested files, including instagram-account-warning.lock)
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

# 3) Legacy adapters/threads/threads_cookies.json -> ~/.sipher/.sipher-auth/threads_cookies.json
if [ -f "$OLD_DIR/adapters/threads/threads_cookies.json" ] && [ ! -e "$TARGET_AUTH/threads_cookies.json" ]; then
    cp -p "$OLD_DIR/adapters/threads/threads_cookies.json" "$TARGET_AUTH/threads_cookies.json"
fi
```

**Verify from `<plugin-root>`** (importing `fast_scrape` needs the FULL profile in your shared venv):

```powershell
# Windows PowerShell
$SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }
& "$SipherHome\.venv\Scripts\python.exe" -c "from core import paths; from adapters.threads import fast_scrape; print('env:', paths.env_file()); print('ig_session:', paths.login_path('INSTAGRAM_SESSION_FILE')); print('threads:', fast_scrape._cookie_file()); print('locks:', [str(p) for p in paths.account_warning_lock_candidates() if p.exists()])"
```

```bash
# macOS / Linux (Bash)
"${SIPHER_HOME:-$HOME/.sipher}/.venv/bin/python" -c "from core import paths; from adapters.threads import fast_scrape; print('env:', paths.env_file()); print('ig_session:', paths.login_path('INSTAGRAM_SESSION_FILE')); print('threads:', fast_scrape._cookie_file()); print('locks:', [str(p) for p in paths.account_warning_lock_candidates() if p.exists()])"
```

Do not delete your old folder right away: verify that the plugin reads your expected `.env.local`, login files, and warning locks (and check any absolute paths stored in `.env.local`) before removing it.

### Login files

Platforms that need a login read the path of your cookie or session file from `SIPHER_HOME/.env.local` (default `~/.sipher/.env.local`; when `SIPHER_HOME` is unset and an existing `.env.local` sits in the sipher folder, that file is still read) or an environment variable of the same name. Relative paths resolve from the folder containing the active `.env.local`. Keep the files and shared locks in `SIPHER_HOME/.sipher-auth/` (default `~/.sipher/.sipher-auth/`) — git ignores it, so the files are never committed or shipped. New Instagram account-warning locks are also written there, and when `SIPHER_HOME` is unset both `~/.sipher/.sipher-auth/` and the sipher folder's `.sipher-auth/` are checked before any session request. A command-line option (such as `--profile-dir`) wins over these keys.

| Platform | Key | What goes there |
|---|---|---|
| X | `X_COOKIES_FILE` | Netscape-format cookie file exported from a browser logged in to x.com |
| Threads | `THREADS_COOKIES_FILE` | Cookie file for a logged-in session: the JSON written by `python -m adapters.threads.threads_scraper_v2 --login`, a cookie export from a browser extension (JSON), or a Netscape cookies.txt — sipher tells them apart by content. When both `THREADS_COOKIES_FILE` and `SIPHER_HOME` are unset, an existing `adapters/threads/threads_cookies.json` is still used; otherwise it defaults to `~/.sipher/.sipher-auth/threads_cookies.json` (or `$SIPHER_HOME/.sipher-auth/threads_cookies.json` when `SIPHER_HOME` is set), creating parent folders on `--login` |
| Facebook | `FACEBOOK_PROFILE_DIR` | Browser profile folder for the persistent login |
| Facebook | `FACEBOOK_COOKIES_FILE` | Netscape cookie file for the `cookies_txt` login. Without `--auth-mode`, sipher picks the mode automatically — the order is in `resolve_auth_mode()` in `adapters/facebook/auth.py` |
| Instagram (default) | `SIPHER_ASIDE_EXE` | Optional **environment variable only** (not read from `.env.local`) for an absolute path to the `aside` CLI binary; when unset or empty, checks `aside` on `PATH` and then `~/.aside/cli/aside.exe`. Requires Aside installed and logged in to Instagram |
| Instagram (opt-in) | `INSTAGRAM_SESSION_FILE` | Only needed when using `--collector instaloader` (default Instagram path uses `aside`). instaloader session file (`instaloader --login <user>` writes one) |

```bash
# .env.local
X_COOKIES_FILE=.sipher-auth/x_cookies.txt
THREADS_COOKIES_FILE=.sipher-auth/threads_cookies.json
FACEBOOK_PROFILE_DIR=.sipher-auth/facebook-profile
# Only needed when explicitly passing --collector instaloader:
# INSTAGRAM_SESSION_FILE=.sipher-auth/instagram-session
```

`SIPHER_ASIDE_EXE` (for Instagram default, TikTok and Facebook `--collector aside`) is read from the process environment only, not from `.env.local`.

X only serves a conversation to a logged-in session, so the X adapter needs its cookies:

```bash
python -m core fetch "https://x.com/someone/status/XXXX" --json
```

A login file is your login session — keep it in `.sipher-auth/` and never commit it. If `X_COOKIES_FILE` is unset, points to a missing file, or the cookies have expired, the fetch ends with an `AuthRequired` error. X downloads use `gallery-dl` (already installed with the LITE profile); a system `ffprobe`, if present, measures the real size of downloaded media (`meta.media_files[].size_source` is `probe`; without it, X's declared size is used and `size_source` is `sidecar`).

---

## Language

The pipeline is **language-agnostic** and adapts to you automatically:

- **The first time OCR runs, sipher detects your OS locale** and stores it as `SIPHER_LANG` in `.env.local` — edit it anytime (e.g. `SIPHER_LANG=en`, `ja`, `ko`).
- Vision OCR follows this setting. Korean uses a Korean-tuned prompt; every other language gets a language-neutral one.
- Transcription detects the spoken language per file. To force one, set `SIPHER_TRANSCRIBE_LANG` (e.g. `SIPHER_TRANSCRIBE_LANG=en`).
- CLI help and `.env.example` are bilingual (English + Korean).

---

## Known Limitations

- **Instagram default `aside` CLI dependency**: The default Instagram collector requires the `aside` CLI to be installed and logged in to Instagram. In environments where `aside` is not installed or not logged in, pass `--collector instaloader` explicitly (with `INSTAGRAM_SESSION_FILE`; there is no automatic fallback).
- **Instagram `--collector instaloader` account lock/warning risk**: Using cookie/session authentication with `--collector instaloader` can be flagged by Instagram as automated activity, which can lead to account warnings, login blocks, or account locks. Upstream notes that *"restarting or reinstantiating Instaloader often within short time is prone to cause a 429"* (resulting in a *"temporary ban"*) and that Instagram may issue a *checkpoint challenge* when *"Instagram suspects authentication activity on your account"* ([Instaloader Troubleshooting](https://github.com/instaloader/instaloader/blob/master/docs/troubleshooting.rst), MIT).
- **Facebook URLs and size limits**: On the default path, reels are saved as two files, video and audio. Comments and replies are collected on both the default path (`--smart` ON) and the `--collector aside` reel path; `meta.comments_label` may still be `partial` when Facebook stops growing (`stopped_no_growth`), hits `--limit`, or encounters a partial chunk failure, or `fetch_failed` if the panel never becomes ready. `fb.watch` and `fb.com` URLs are not accepted; use the `facebook.com` URL or the link copied from the post's Share menu (`/share/…`). Videos on `/videos/` and `/watch` that are served as separate video and audio segments (DASH) are not downloaded. Body text is limited to the first 5,000 characters and photos to 80 per post.
- **TikTok `403 Forbidden`**: The default `gallery-dl` path retries automatically on 403. If TikTok keeps refusing, the fetch ends with a `blocked` error; run it again later. `--collector aside` is available as an opt-in read-only alternative (no media download; stops on login, captcha or account-warning screens).
- **YouTube comments**: If `youtube-comment-downloader` is missing ([Install separately](#install-separately)) or the lookup is refused, `meta.comments_label` is `"fetch_failed"`. The video, description and everything else are still returned.
- **Generic web `완전수집` (complete) label**: A login or consent screen longer than 200 characters that comes back shorter than the page's own text can be reported in the footer as `완전성: 완전수집`, and so can a page whose menus alone exceed 200 characters when its script fails silently. If the body is not what you expected, open the URL in a browser to check.
- **Local file input scope**: Files outside the 26 supported extensions (9 document, 2 text, 6 image, 5 audio, 4 video — including `.epub`) and directory inputs are not supported. Pictures inside documents and scanned image-only PDFs are not automatically OCR'd — convert them to images first.
- **Multi-image OCR external judge latency**: When external free vision judges return HTTP errors (such as 410 or 503) or timeouts, multi-image posts (e.g. 8–9 images) can experience long delays or reach `OCR_POST_DEADLINE`. Pass `--no-ocr` when you only need body text and media downloads.

---

## Documentation

| Doc | Contents |
|---|---|
| [CHANGELOG.md](CHANGELOG.md) | Release history (user-facing changes per version) |
| [README.ko.md](README.ko.md) | Korean usage and setup guide |
| [adapters/README.md](adapters/README.md) | Adapter list & licensing |

---

## License

[MIT](LICENSE). Vendored and third-party components keep their own licenses — see the `LICENSE` file's *Third-party components* section and [adapters/README.md](adapters/README.md).

---

<sub>한국어 안내는 **[README.ko.md](README.ko.md)** 를 참고하세요.</sub>
