r"""
sipher 코어 라우터 CLI — 단일 진입점.

  python -m core fetch <URL|로컬파일> [플랫폼별 옵션...]

fetch : 어떤 지원 플랫폼 URL이든, 또는 존재하는 로컬 파일 경로든 → 사람용
        Markdown(기본, stdout). 플랫폼을 host로 판별해 해당 어댑터로 위임하거나
        (core.fetch), 로컬 파일이면 core.local로 위임한다. 옵션은 플랫폼마다
        다르므로 라우터는 공통 옵션만 명시하고 나머지는 각 어댑터 전용 CLI를
        쓰도록 안내한다.

출력 옵션:
  (플래그 없음)     사람용 Markdown을 stdout에 출력(미디어 경로는 절대경로)
  --json            정규화 JSON을 stdout에 출력(기존과 바이트 동일, 하위 호환)
  --out FILE        Markdown(기본) 또는 --json과 함께면 JSON을 FILE에 저장.
                    stdout에는 저장 경로 한 줄만 출력. Markdown 저장 시 미디어
                    경로는 FILE 위치 기준 상대경로(크로스 드라이브면 절대경로).

공통 옵션:
  --media-dir DIR   미디어 다운로드 대상 디렉토리
  --download        smart off 또는 명시 opt-in에서 이미지/영상 다운로드 강제
  --deep            (threads) fast pass 생략, 재귀 크롤부터
                    (facebook) 사진 묶음 페이지까지 확장(글 밖 앨범 사진이 섞일 수 있음)
  --auto            (threads) fast pass 불완전 시 자동 deep 승격
  --max-pages N     (threads/web) 최대 수집 페이지 수 (web 기본 3, 최대 10)
  --max-replies N   (x) 타인 답글 상한(기본 100) — 저자 이어쓰기·저자 대댓글은 자르지 않음
  --from-start      (youtube) 라이브를 처음부터
  --smart/--no-smart smart 전량추출(기본 ON). URL만 넣으면 플랫폼별 미디어 다운로드,
                    OCR, 전사, 첫댓글(지원 플랫폼)을 자동 시도한다.
  --ocr/--no-ocr    OCR 강제 on/off. 미지정 시 smart에 위임, --no-ocr로 비용 opt-out.
  --transcribe/--no-transcribe
                    전사 강제 on/off. 미지정 시 smart에 위임, 로컬 AV는 기본 자동이나
                    --no-transcribe가 명시되면 실행하지 않는다.
  --whisper-model M (--transcribe와 함께) 로컬 전사 모델명(미지정 시 도구 기본값)
  --whisper-device D (--transcribe와 함께) whisper 디바이스(미지정 시 도구 기본값 cuda)
  --whisper-compute C (--transcribe와 함께) whisper compute type(미지정 시 도구 기본값
                    float16). CPU 디바이스는 int8 필요, float16은 GPU 전용.

facebook 인증/옵션 (facebook):
  --profile-dir DIR       persistent 인증 모드의 브라우저 프로필 디렉토리
  --auth-mode MODE        persistent/browser/cookies_txt 중 하나(기본: 자동 선택 — 순서는
                          adapters/facebook/auth.py의 resolve_auth_mode())
  --cookies-path PATH     cookies_txt 인증 모드의 쿠키 파일 경로
  --browser NAME          browser 인증 모드에서 쿠키를 읽어 올 브라우저(기본: firefox)
  --no-headless           headful로 브라우저 실행(기본: headless)
  --no-video              영상(T4) 보강 생략(기본: 영상 포함)

X 인증 (x):
  X 포스트는 로그인 쿠키가 필요하다. x.com 로그인 세션의 쿠키 파일(넷스케이프 형식) 경로를
  .env.local 또는 환경변수 X_COOKIES_FILE에 적는다. 미설정·파일 없음·만료이면 빈 결과가
  아니라 AuthRequired 오류로 끝난다.

web 옵션 (범용 폴백, 7플랫폼 host 미매칭 http(s) URL 대상):
  --js auto|true|false    auto(기본, SSR 껍데기 의심 시 자동 JS 렌더 승격)/
                          true(항상 JS 렌더 강제)/false(정적 tier1만)
  --timeout N             tier1 요청 타임아웃 초(기본 25)

Threads progress / partial 결과:
  Threads progress event는 stderr JSON Lines로 나오며 stdout에는 최종 결과만 나온다.
  root post를 확보한 뒤 continuation 시간이 끝난 `partial`은 수집 실패가 아니다.
  호출자는 meta.author_thread.resolution.status와 partial_reason을 확인한다.

플랫폼 전용 옵션 전체는 각 어댑터 CLI 참조(python -m adapters.<platform>.cli).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shlex
import sys
from pathlib import Path

from . import paths as _paths


_PS_SINGLE_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")


def _ps_single_quote(text: str) -> str:
    """PowerShell 단일 인용 리터럴로 감싼다(ASCII ' 및 Unicode 굽은 아포스트로피 4종 이스케이프)."""
    for ch in _PS_SINGLE_QUOTES:
        text = text.replace(ch, ch + ch)
    return f"'{text}'"


def _dependency_missing_message(exc: ModuleNotFoundError) -> str:
    """파이썬 의존성 누락 시 실행할 준비 명령을 한/영으로 안내한다."""
    missing = getattr(exc, "name", None) or str(exc)
    if _paths.env_sipher_home() is not None:
        venv_path = _paths.sipher_home() / ".venv"
        ps_venv = _ps_single_quote(str(venv_path))
        sh_venv = shlex.quote(str(venv_path))
    else:
        ps_venv = r'"$HOME\.sipher\.venv"'
        sh_venv = '"$HOME/.sipher/.venv"'
    return (
        f"Missing Python dependency: {missing}\n"
        "Install dependencies into your shared Sipher virtualenv (SIPHER_HOME/.venv, default ~/.sipher/.venv):\n"
        f"  Windows (PowerShell): powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Profile lite -VenvDir {ps_venv}\n"
        f"  macOS/Linux (Bash):   bash scripts/setup.sh lite --venv-dir {sh_venv}\n"
        "  (Use full instead of lite for Threads/Facebook/Instagram/X, or pip install -r requirements-lite.txt / requirements-full.txt.)\n"
        f"(파이썬 의존성이 없습니다: {missing}\n"
        " 공유 가상환경(SIPHER_HOME/.venv, 기본 ~/.sipher/.venv)에 의존성을 설치하세요:\n"
        f"   Windows: powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Profile lite -VenvDir {ps_venv}\n"
        f"   macOS/Linux: bash scripts/setup.sh lite --venv-dir {sh_venv}\n"
        "   전체 프로필은 lite 대신 full을 지정하거나 pip install -r requirements-lite.txt / requirements-full.txt 를 실행하세요.)"
    )


try:
    from . import SUPPORTED_PLATFORMS, detect_platform, fetch
    from .render import render_markdown
except ModuleNotFoundError as _boot_exc:
    print(_dependency_missing_message(_boot_exc), file=sys.stderr)
    raise SystemExit(1) from _boot_exc

_log = logging.getLogger(__name__)


def _write_threads_progress(event: dict) -> None:
    """Threads 수집 진행은 stderr JSONL로만 내보내 stdout 결과 계약을 보존한다."""
    print(json.dumps({"type": "progress", **event}, ensure_ascii=False), file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    # CLI help는 영어 우선 + 한국어 병기.
    ap = argparse.ArgumentParser(
        prog="sipher",
        description=(
            "Siphon any URL or file into normalized content. Supported: YouTube, Threads, Facebook, "
            "Instagram, TikTok, Naver Blog, X (x.com / twitter.com), any other web page, local files "
            "(아무 URL·파일을 정규화된 콘텐츠로. 지원: YouTube, Threads, Facebook, Instagram, TikTok, "
            "네이버 블로그, X(x.com·twitter.com), 그 밖의 웹 페이지, 로컬 파일)."
        ))
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="debug logging (debug 로그)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pf = sub.add_parser(
        "fetch",
        help="URL/local file → human Markdown (default) or JSON; platform auto-detected "
             "(URL/로컬파일 → 사람용 Markdown(기본) 또는 JSON, 플랫폼 자동 판별)",
        description=(
            "Threads progress is written as JSON Lines to stderr; stdout remains the final result. "
            "A Threads partial result means the root post was collected but one or more author "
            "continuations were unresolved before the time budget. Read "
            "meta.author_thread.resolution.status and partial_reason "
            "(Threads 진행 event는 stderr JSON Lines, stdout은 최종 결과만 출력. partial은 root 수집 후 "
            "continuation 일부가 시간 예산 안에 해소되지 않은 정상 결과이며 resolution.status/partial_reason을 확인). "
            "Login files: platforms that need a login read their cookie/session file path from "
            "SIPHER_HOME/.env.local (default ~/.sipher/.env.local; if SIPHER_HOME is unset and an "
            "existing .env.local sits in the sipher folder, that file is still read) or the "
            "same-named environment variable; relative paths resolve from that .env.local folder. "
            "Keys: X_COOKIES_FILE, THREADS_COOKIES_FILE, FACEBOOK_PROFILE_DIR, FACEBOOK_COOKIES_FILE, "
            "INSTAGRAM_SESSION_FILE. Keep the files in .sipher-auth/ under SIPHER_HOME (default "
            "~/.sipher/.sipher-auth/; ignored by git). Shared locks also live in that .sipher-auth/ "
            "folder across plugin versions. A command-line option wins over .env.local. "
            "X posts need your x.com login cookies (Netscape-format file); without valid cookies the "
            "fetch ends with an AuthRequired error, never an empty result. "
            "Facebook opens one post at a time (serialized automatically; no concurrent windows or jobs). "
            "(로그인 파일: 로그인이 필요한 플랫폼은 SIPHER_HOME/.env.local(기본 ~/.sipher/.env.local; "
            "SIPHER_HOME 미설정이고 sipher 폴더에 기존 .env.local이 있으면 그대로 사용) 또는 같은 이름의 "
            "환경변수에서 쿠키·세션 파일 경로를 읽고, 상대경로는 그 .env.local이 있는 폴더 기준. "
            "파일과 공유 잠금은 SIPHER_HOME/.sipher-auth/(기본 ~/.sipher/.sipher-auth/)에 둔다(git 제외). "
            "명령줄 옵션이 .env.local보다 우선. X는 로그인 쿠키 필수 — 없거나 만료되면 AuthRequired 오류. "
            "페이스북은 한 번에 하나씩만 연다 — 여러 창·작업 동시 실행 자동 직렬화)."
        ))
    pf.add_argument("url", help="URL or local file path (URL 또는 로컬 파일 경로)")
    pf.add_argument("--collector", choices=["aside", "instaloader"], default=None,
                    help="aside: read-only browser collection (Instagram default: cookie-free 1x original media "
                         "download; single post/reel URL only, adapter enforces 1-at-a-time lock, min interval, "
                         "and hourly window cap, reporting next retry time on limit without queuing or cookie "
                         "fallback; stop on first warning/login/block. TikTok opt-in: no media download; stop on "
                         "login/captcha/account-warning. Facebook opt-in: reads one post in your Aside "
                         "browser without a cookie file, staying 20-40s on the post and 6-12s per photo). instaloader: Instagram cookie-session "
                         "path, explicit only (subject to account rate limit/lock). "
                         "(aside: Instagram 기본[원본 미디어 1회 내려받기 · 단일 URL 1건만 허용 · 동시 1건 잠금/최소 간격/"
                         "시간당 상한 자동 적용 및 초과 시 대기열·쿠키 전환 없이 재시도 시각 안내 · 첫 경고/로그인/차단 시 "
                         "즉시 중단] · TikTok 선택[미디어 없음 · 로그인/캡차/계정 경고 시 즉시 중단] · Facebook 선택[쿠키 파일 없이 글 하나를 읽음 · "
                         "글 20~40초·사진 장당 6~12초 머묾]. instaloader: "
                         "Instagram 쿠키 세션 경로, 명시할 때만[계정 제한·잠금 유지])")
    pf.add_argument("--json", action="store_true", dest="json_output",
                     help="print normalized JSON to stdout (정규화 JSON을 stdout에 출력)")
    pf.add_argument("--out", default=None, dest="out_file",
                     help="write result to FILE — Markdown by default, JSON with --json; "
                          "stdout prints the saved path only "
                          "(결과를 FILE에 저장, stdout엔 저장 경로만 출력)")
    pf.add_argument("--media-dir", default=None, dest="media_dir",
                     help="directory for downloaded media (다운로드 미디어 저장 디렉토리)")
    pf.add_argument("--download", action="store_true",
                     help="force media download when smart is off or adapter-specific opt-in is needed "
                          "(미디어 다운로드 강제)")
    pf.add_argument("--deep", action="store_true",
                     help="(threads) force deep crawl; (facebook) also open the photo-set page, may include "
                          "album photos outside the post "
                          "(threads: deep 크롤 강제, facebook: 사진 묶음 페이지까지 확장 — 글 밖 사진이 섞일 수 있음)")
    pf.add_argument("--auto", action="store_true",
                     help="(threads) fast pass, auto-escalate to deep when incomplete "
                          "(fast 후 불완전하면 deep 자동 승격)")
    pf.add_argument("--all-comments", action="store_true", dest="all_comments",
                    help="(threads) keep other users' replies in the fast pass "
                         "(타인 댓글도 수집, 기본은 원글 및 저자 연속글만)")
    pf.add_argument("--max-pages", type=int, default=None, dest="max_pages",
                     help="(threads/web) page cap; web default 3, maximum 10; threads --deep default 100 "
                          "(최대 페이지 수: web 기본 3·최대 10, threads --deep 기본 100)")
    pf.add_argument("--max-replies", type=int, default=None, dest="max_replies",
                     help="(x) cap on other users' replies, default 100; author thread and "
                          "author replies are never cut (타인 답글 상한, 저자 글은 자르지 않음)")
    pf.add_argument("--limit", type=int, default=None, dest="comment_limit",
                     help="(facebook) cap on collected comments; omit to collect all available "
                          "comments (댓글 수집 개수 상한, 미지정 시 끝까지 수집)")
    pf.add_argument("--from-start", action="store_true", dest="from_start",
                     help="(youtube) capture a live stream from the beginning "
                          "(라이브를 처음부터)")
    pf.add_argument("--with-transcript", action="store_true", dest="with_transcript",
                     help="(youtube) fill transcript from native subtitles via "
                          "youtube-transcript-api (installed by the setup script); turned off by "
                          "--no-transcribe (네이티브 자막을 transcript로, 설치 스크립트가 함께 설치, "
                          "--no-transcribe를 주면 꺼짐)")
    pf.add_argument("--sub-langs", default=None, dest="sub_langs",
                     help="(youtube) subtitle language priority CSV, default ko,en "
                          "(자막 언어 우선순위 CSV)")
    pf.add_argument("--smart", action=argparse.BooleanOptionalAction, default=True,
                     help="download media and run OCR, transcription and first-comment collection "
                          "automatically, default ON; --no-smart = opt in per flag "
                          "(smart 전량추출(기본 ON): 주소만 넣으면 미디어 다운로드+OCR+전사+"
                          "첫댓글까지 자동. --no-smart면 개별 플래그로만 켬)")
    pf.add_argument("--ocr", action=argparse.BooleanOptionalAction, default=None,
                     help="OCR 인리치 강제 on/off(미지정=smart 위임, --no-ocr로 비용 opt-out) "
                          "(media_paths[] 이미지를 설정된 비전 OCR 로스터(OCR_CANDIDATES/OCR_JUDGES)로)")
    pf.add_argument("--transcribe", action=argparse.BooleanOptionalAction, default=None,
                     help="전사 강제 on/off(미지정=smart 위임, --no-transcribe로 opt-out) "
                          "(오디오/영상을 로컬 전사 도구로, 없거나 실패하면 Groq로 전송해 전사). "
                          "Local tool first, then the audio is sent to Groq if GROQ_API_KEY is set. Spoken language is auto-detected per file; "
                          "force it with SIPHER_TRANSCRIBE_LANG (e.g. en). "
                          "(전사 언어는 파일마다 자동 감지, 강제하려면 SIPHER_TRANSCRIBE_LANG)")
    pf.add_argument("--whisper-model", default=None, dest="whisper_model",
                     help="(--transcribe) local transcription model, tool default "
                          "(로컬 전사 모델명, 미지정 시 도구 기본값)")
    pf.add_argument("--whisper-device", default=None, dest="whisper_device",
                     help="(--transcribe) whisper device, tool default cuda "
                          "(whisper 디바이스)")
    pf.add_argument("--whisper-compute", default=None, dest="whisper_compute",
                     help="(--transcribe) whisper compute type, tool default float16 — "
                          "CPU needs int8 (compute type, CPU는 int8 필요)")
    pf.add_argument("--profile-dir", default=None, dest="profile_dir",
                     help="(facebook) browser profile dir for persistent auth, default "
                          "FACEBOOK_PROFILE_DIR in .env.local "
                          "(persistent 인증 모드의 브라우저 프로필 디렉토리)")
    pf.add_argument("--auth-mode", default=None, dest="auth_mode",
                     choices=["persistent", "browser", "cookies_txt"],
                     help="(facebook) auth mode, default auto-select — the order is in "
                          "resolve_auth_mode() in adapters/facebook/auth.py "
                          "(인증 모드, 기본은 자동 선택 — 순서는 adapters/facebook/auth.py의 "
                          "resolve_auth_mode())")
    pf.add_argument("--cookies-path", default=None, dest="cookies_path",
                     help="(facebook) cookie file for cookies_txt mode, default "
                          "FACEBOOK_COOKIES_FILE in .env.local "
                          "(cookies_txt 인증 모드의 쿠키 파일 경로)")
    pf.add_argument("--browser", default=None, dest="browser_name",
                     help="(facebook) browser to read cookies from with --auth-mode browser, default firefox "
                          "(--auth-mode browser에서 쿠키를 읽어 올 브라우저)")
    pf.add_argument("--no-headless", action="store_false", dest="headless", default=None,
                     help="(facebook) run the browser headful, default headless "
                          "(headful로 브라우저 실행)")
    pf.add_argument("--no-video", action="store_false", dest="with_video", default=None,
                     help="(facebook) skip video enrichment, default on "
                          "(영상 보강 생략, 기본은 포함)")
    pf.add_argument("--js", default=None, choices=["auto", "true", "false"], dest="js_mode",
                     help="(web) auto = escalate to JS render when the page looks like an "
                          "SSR shell (default) / true = force render / false = static tier1 "
                          "only (auto=SSR 껍데기 의심 시 자동 승격/true=강제 렌더/false=정적만)")
    pf.add_argument("--timeout", type=int, default=None, dest="web_timeout",
                     help="(web) tier1 request timeout in seconds, default 25 "
                          "(tier1 요청 타임아웃 초)")

    pd = sub.add_parser("detect",
                        help="URL → print platform name only, no fetching "
                             "(플랫폼 이름만 출력, 위임 없음)")
    pd.add_argument("url", help="URL to classify (판별할 URL)")

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    if args.cmd == "detect":
        try:
            print(detect_platform(args.url))
        except ValueError as e:
            print(f"오류: {e}", file=sys.stderr)
            return 1
        return 0

    # 라우터는 어댑터가 실제로 받는 옵션만 추려서 넘긴다 — None/False 기본값을
    # 그대로 전달하면 옵션 미지원 어댑터(youtube에 --deep 등)가 TypeError를
    # 내므로, 사용자가 명시한 것만 kwargs로 구성한다.
    kwargs: dict = {}
    if args.collector is not None:
        kwargs["collector"] = args.collector
    if args.media_dir is not None:
        kwargs["media_dir"] = args.media_dir
    if args.download:
        kwargs["download"] = True
    if args.deep:
        kwargs["deep"] = True
    if args.auto:
        kwargs["auto"] = True
    if args.all_comments:
        kwargs["all_comments"] = True
    if args.max_pages is not None:
        kwargs["max_pages"] = args.max_pages
    if args.max_replies is not None:
        kwargs["max_replies"] = args.max_replies
    if args.comment_limit is not None:
        kwargs["limit"] = args.comment_limit
    if args.from_start:
        kwargs["from_start"] = True
    if args.with_transcript:
        kwargs["with_transcript"] = True
    if args.sub_langs is not None:
        kwargs["sub_langs"] = args.sub_langs
    if args.profile_dir is not None:
        kwargs["profile_dir"] = args.profile_dir
    if args.auth_mode is not None:
        kwargs["auth_mode"] = args.auth_mode
    if args.cookies_path is not None:
        kwargs["cookies_path"] = args.cookies_path
    if args.browser_name is not None:
        kwargs["browser_name"] = args.browser_name
    if args.headless is not None:
        kwargs["headless"] = args.headless
    if args.with_video is not None:
        kwargs["with_video"] = args.with_video
    if args.js_mode is not None:
        kwargs["js"] = {"auto": "auto", "true": True, "false": False}[args.js_mode]
    if args.web_timeout is not None:
        kwargs["timeout"] = args.web_timeout

    # Threads adapter만 progress callback을 받는다. 다른 adapter에 공통 kwarg를
    # 흘려 TypeError를 내지 않도록 host 판별 후에만 넣는다.
    try:
        if detect_platform(args.url) == "threads":
            kwargs["progress"] = _write_threads_progress
    except ValueError:
        pass

    try:
        result = fetch(
            args.url,
            smart=args.smart,
            ocr=args.ocr,
            transcribe=args.transcribe,
            comments=True if args.comment_limit is not None else None,
            whisper_model=args.whisper_model,
            whisper_device=args.whisper_device,
            whisper_compute=args.whisper_compute,
            **kwargs,
        )
    except KeyboardInterrupt:
        print("\n중단됨", file=sys.stderr)
        return 130
    except ModuleNotFoundError as e:
        print(_dependency_missing_message(e), file=sys.stderr)
        return 1
    except (ValueError, RuntimeError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    except TypeError as e:
        # 옵션이 해당 플랫폼 어댑터 계약에 없음.
        platform = None
        try:
            platform = detect_platform(args.url)
        except ValueError:
            pass
        hint = f" — {platform} 어댑터가 받지 않는 옵션일 수 있음" if platform else ""
        print(f"오류: 잘못된 옵션{hint}: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"오류[{type(e).__name__}]: {e}", file=sys.stderr)
        return 1

    meta = result.get("meta") or {}
    if result.get("platform") == "web" and meta.get("content_label") in ("failed", "ssrf_blocked"):
        print(f"오류: 웹 수집 실패(content_label={meta['content_label']}, verdict={meta.get('verdict')}) "
              "— 저장하지 않음", file=sys.stderr)
        return 1

    try:
        if args.out_file:
            out_path = Path(args.out_file)
            if args.json_output:
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(result, f, ensure_ascii=False, indent=2)
                    f.write("\n")
            else:
                md = render_markdown(
                    result, path_mode="relative", relative_to=out_path.resolve().parent
                )
                with open(out_path, "w", encoding="utf-8") as f:
                    f.write(md)
            print(f"저장됨: {os.path.abspath(out_path)}")
            return 0

        if args.json_output:
            json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
            sys.stdout.write("\n")
        else:
            sys.stdout.write(render_markdown(result, path_mode="absolute"))
        return 0
    except Exception as e:
        print(f"오류[{type(e).__name__}]: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

