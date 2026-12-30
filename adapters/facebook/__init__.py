r"""
sipher-fb 어댑터(패키지) — 독립 도구.

공개 API:
- `fetch(url) -> 정규화 dict`         : 단일 포스트 permalink → 정규화 JSON(이미지 풀사이즈+영상 보강)
- `scrape(target) -> list[정규화 dict]`: 프로필/페이지 타임라인 전체 → 정규화 JSON 배열
- `parse_url(url) -> (kind, target)`  : 'post'(permalink) vs 'profile'(타임라인) 분류
- `normalize(post, source)`           : 중간 post dict → sipher 정규화 스키마
- 서브모듈 auth / scrape / refetch_images / refetch_video

sipher 내부 미-import 경계 유지 → `git subtree split`로 추출 가능.
playwright는 fetch/scrape 실행 시에만 지연 import(normalize/parse_url은 의존성 없이 테스트 가능).

정규화 스키마: { source, platform, body_text, comments[], ocr_text[], transcript, media_paths[], meta }
설계: docs/00-overview.md §6, adapters/naver_blog 참조 구현과 동일 계약.
"""
from __future__ import annotations

from contextlib import contextmanager
import logging
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import auth, refetch_images, refetch_video, scrape

__all__ = ["fetch", "scrape_profile_normalized", "parse_url", "normalize",
           "auth", "scrape", "refetch_images", "refetch_video"]

_log = logging.getLogger(__name__)
# Facebook은 한 번에 하나씩만 연다(여러 창·작업 동시 실행 금지, 횟수·건수 상한 없음).
# aside 경로(facebook-aside.lock)와 같은 파일 락을 공유해 기본 경로·aside 경로 간 동시 실행도 막는다.
_FACEBOOK_LOCK_NAME = "facebook-aside"
_FACEBOOK_LOCK_TIMEOUT = 900.0
_THREAD_LOCK = threading.Lock()


@contextmanager
def _facebook_lock(timeout: float | None = None):
    """Facebook 수집을 한 번에 하나씩 차례로 실행한다(Instagram 파일 락 재사용, 횟수 상한 없음)."""
    from adapters.instagram import aside as _ig_aside

    wait_timeout = _FACEBOOK_LOCK_TIMEOUT if timeout is None else float(timeout)
    guard_dir = _ig_aside._guard_dir()
    guard_dir.mkdir(parents=True, exist_ok=True)
    lock_path = guard_dir / f"{_FACEBOOK_LOCK_NAME}.lock"
    deadline = time.monotonic() + max(0.0, wait_timeout)
    acquired = _THREAD_LOCK.acquire(timeout=max(0.0, wait_timeout))
    if not acquired:
        raise RuntimeError(
            "Facebook 동시 실행 잠금 대기 시간을 초과했습니다. 다른 Facebook 수집이 끝난 뒤 다시 시도하세요."
        )
    try:
        remaining = max(0.0, deadline - time.monotonic())
        try:
            with _ig_aside._file_lock(lock_path, timeout=remaining):
                yield
        except _ig_aside.InstagramAsideError as exc:
            raise RuntimeError(
                "Facebook 동시 실행 잠금 대기 시간을 초과했습니다. 다른 Facebook 수집이 끝난 뒤 다시 시도하세요."
            ) from exc
    finally:
        _THREAD_LOCK.release()

# 포스트(개별 글) 식별자 — 하나라도 있으면 'post'. 없으면 'profile/page' 타임라인.
# /share/p/<id> (포스트)·/share/v/<id> (영상)·/share/r/ 등 공유 단축링크도 개별 글 → post.
# (실제 페이지는 redirect되며 page.goto가 따라감)
_POST_MARKERS = re.compile(
    r"(/posts/|/permalink\.php|story_fbid=|/videos/|/watch|/share/|[?&]fbid=|/photo)", re.I)
# 릴스·그룹 글은 번호까지 있어야 글이다 — /reel/·/reels/·그룹 첫 화면은 글이 아니다.
# 그룹 이름은 영문·숫자·점이고 영숫자가 하나는 있어야 한다 — `.`·`..`·`%2e`는 브라우저가 경로를 접는다.
_POST_PATHS = re.compile(
    r"^https?://[^/?#]+/(?:reel|groups/\.*[a-z0-9][a-z0-9.]*/permalink)/[0-9]+/?(?:[?#]|$)", re.I | re.A)


def parse_url(url: str) -> tuple[str, str]:
    """FB URL → ('post'|'profile', 정규 target).

    facebook.com 외 호스트/형식은 scrape.resolve_target이 ValueError를 던진다(입력검증).
    post 마커(posts/permalink/story_fbid/videos/fbid/photo)가 있거나 경로가 /reel/<번호>·
    /groups/<그룹>/permalink/<번호>이면 'post', 없으면 'profile'.
    """
    target = scrape.resolve_target(url)  # facebook.com 검증 + 프로필ID→URL 정규화
    kind = "post" if _POST_MARKERS.search(url) or _POST_PATHS.match(url) else "profile"
    return kind, target


# round-14: comments=True인데 보강 자체가 실패/미실행이면 이 상수로 라벨 결정.
# fetch()가 comments=False(기본, 옵트인 안 함)면 아예 comments_raw를 안 넘기므로
# "not_collected"가 기본 유지된다(§정직 라벨 — 하위호환).
_DEFAULT_COMMENTS_LABEL = "not_collected"


def _merge_enriched(permalink: str, *, base: dict | None = None,
                    img: dict | None = None, vid: dict | None = None,
                    cmt: dict | None = None) -> dict:
    """scrape 중간 dict + 이미지/영상/댓글 보강 결과 → 통합 post dict(normalize 입력)."""
    base = base or {}
    img = img or {}
    vid = vid or {}
    # 본문: 보강(더보기 펼친) 텍스트 우선, 없으면 scroll 단계 텍스트
    text = img.get("text") or base.get("text") or ""
    merged = {
        "permalink": permalink,
        "text": text,
        "image_urls": img.get("image_urls") or base.get("image_urls") or [],
        "local_images": img.get("local_images") or base.get("local_images") or [],
        "fullsize_label": img.get("fullsize_label", base.get("image_label", "none")),
        "video_urls": vid.get("video_urls") or base.get("video_urls") or [],
        "local_videos": vid.get("local_videos") or [],
        "video_label": vid.get("video_label", "none"),
        "final_url": vid.get("final_url"),
        "post_video_count": vid.get("post_video_count"),
        "likes": base.get("likes"),
        "comments": base.get("comments"),  # FB가 노출하는 댓글 "개수"(기존 필드, 본문 정규식 파싱)
    }
    if cmt is not None:  # comments=True 옵트인일 때만 채움(기본은 키 자체가 없어 정직 not_collected 유지)
        merged["comments_raw"] = cmt.get("comments") or []
        merged["comments_label"] = cmt.get("comments_label", "none")
        if "comment_collection_mode" in cmt:
            merged["comment_collection_mode"] = cmt["comment_collection_mode"]
        if cmt.get("comments_meta") is not None:
            merged["comments_meta"] = cmt["comments_meta"]
    return merged


# R01-H1: 글 종류 표지. 실행기 임시 규칙(continuous_runner.py)의 표지에 fb.watch/를 더했다.
_REEL_URL = re.compile(r"(/reels?/|/share/r/)", re.I)
_VIDEO_URL = re.compile(r"(/videos/|/watch|/share/v/|fb\.watch/)", re.I)


def _post_kind(url: str | None) -> str:
    """주소 → 글 종류 "reel" | "video" | "post"(그 밖·빈 값)."""
    if not url:
        return "post"
    if _REEL_URL.search(url):
        return "reel"
    if _VIDEO_URL.search(url):
        return "video"
    return "post"


def normalize(post: dict, *, source: str) -> dict:
    """중간 post dict → sipher 정규화 스키마(platform=facebook). 공개 API.

    round-14: post에 "comments_raw"/"comments_label" 키가 있으면(=fetch(comments=True)
    옵트인 경로) Threads 동형 comments[]로 채운다. 없으면(기본 comments=False) 기존
    하위호환 동작 그대로 — comments=[] + meta.comments_label="not_collected".

    round-B(.handoff/rounds/round-B-first-comment-mode-contract.md): "comments_raw"
    키 존재 여부(`has_comment_attempt`)가 그대로 `comment_collection_mode`
    ("not_requested" | "first_only") 판정에도 쓰인다 — comments=True로 시도됐다면
    성공/실패와 무관하게 "first_only"(정책상 첫 댓글만 시도했다는 사실 자체를 표시,
    실제 성공/실패는 기존 `comments_label`이 표현). `comment_collection_mode`는
    `comments_label`을 대체하지 않는 별도 축이다.
    """
    local_images = post.get("local_images") or []
    local_videos = post.get("local_videos") or []
    has_comment_attempt = "comments_raw" in post
    comments_raw = post.get("comments_raw") or []
    def _norm_comment(c: dict) -> dict:
        item = {
            "id": c.get("id"),
            "author": c.get("author"),
            "text": c.get("text") or "",
            "likes": c.get("likes"),
            "reply_count": c.get("reply_count", 0),
            "media_paths": c.get("media_paths") or [],
        }
        # R01-H4: 릴스 댓글 구조화 필드(일반 게시물 등 기존 입력에는 키가 없으므로 출력 스키마 무변경)
        if "is_reply" in c:
            item.update({
                "is_reply": bool(c.get("is_reply")),
                "parent_id": c.get("parent_id"),
                "reply_to_author": c.get("reply_to_author"),
                "relative_time": c.get("relative_time"),
                "badges": list(c.get("badges") or []),
            })
        return item

    comments = [_norm_comment(c) for c in comments_raw] if has_comment_attempt else []
    comments_label = post.get("comments_label", _DEFAULT_COMMENTS_LABEL) if has_comment_attempt \
        else _DEFAULT_COMMENTS_LABEL
    comment_collection_mode = (
        post.get("comment_collection_mode")
        if has_comment_attempt and post.get("comment_collection_mode")
        else ("first_only" if has_comment_attempt else "not_requested")
    )
    # R01-H1: 최종 주소(리다이렉트된 page.url)가 릴스·영상이면 그것, 아니면 입력 주소의 종류.
    # post_video_count는 포커스 글 안 <video> 수(모르면 None) — 릴스·영상 주소면 1 이상.
    post_kind = _post_kind(post.get("final_url"))
    if post_kind == "post":
        post_kind = _post_kind(post.get("permalink") or source)
    post_video_count = post.get("post_video_count")
    if not isinstance(post_video_count, int):
        post_video_count = None
    if post_kind in ("reel", "video"):
        post_video_count = max(post_video_count or 0, 1)
    meta = {
            "permalink": post.get("permalink"),
            "image_count": len(post.get("image_urls") or []),
            "video_count": len(post.get("video_urls") or []),  # 페이지 전체 계수(추천·다음 릴스 포함)
            "post_kind": post_kind,
            "post_video_count": post_video_count,
            "local_image_count": len(local_images),
            "local_video_count": len(local_videos),
            "fullsize_label": post.get("fullsize_label", "none"),
            "video_label": post.get("video_label", "none"),
            "likes": post.get("likes"),
            "comment_count": post.get("comments"),
            "comment_count_captured": len(comments) if has_comment_attempt else None,
            "comments_label": comments_label,
            "comment_collection_mode": comment_collection_mode,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    comments_meta = post.get("comments_meta")
    if isinstance(comments_meta, dict):
        meta.update({
            "comments_panel_counter": comments_meta.get("panel_counter_text"),
            "comments_panel_shown": comments_meta.get("panel_shown_count"),
            "comments_panel_total": comments_meta.get("panel_total_count"),
            "comments_button_count": comments_meta.get("button_comment_count"),
            "comments_has_more": comments_meta.get("has_more_button"),
            "comments_top_level_count": comments_meta.get("top_level_count"),
            "comments_expanded_reply_count": comments_meta.get("expanded_reply_count"),
            "comments_collapsed_reply_threads": comments_meta.get("collapsed_reply_threads"),
        })
        if "more_clicks" in comments_meta:
            meta["comments_more_clicks"] = comments_meta.get("more_clicks")
        if "stopped_no_growth" in comments_meta:
            meta["comments_stopped_no_growth"] = comments_meta.get("stopped_no_growth")
        if "sort_switched" in comments_meta:
            meta["comments_sort_switched"] = comments_meta.get("sort_switched")
    return {
        "source": source,
        "platform": "facebook",
        "body_text": post.get("text", ""),
        "comments": comments,
        "ocr_text": [],          # sipher 정규화 단계(어댑터 밖)에서 채움
        "transcript": None,      # 영상 전사는 note-factory/whisper(어댑터 밖)
        "media_paths": list(local_images) + list(local_videos),
        "meta": meta,
    }


def _open_auth(p, *, auth_mode, profile_dir, cookies_path, browser_name, headless):
    return auth.authenticated_context(
        p, auth_mode, profile_dir=profile_dir, cookies_path=cookies_path,
        browser_name=browser_name, headless=headless)


def _validate_limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit은 1 이상의 정수여야 합니다.")
    return limit


def _comment_mode(limit: int | None) -> str:
    return "first_only" if limit == 1 else ("limited" if limit is not None else "all")


def _maybe_fetch_comments(ctx, permalink: str, *, comments: bool,
                          caption_snippet: str | None = None,
                          limit: int | None = None,
                          _visit: scrape._PostVisit | None = None) -> dict | None:
    """comments=True일 때만 scrape.enrich_post_comments 호출(round-14 옵트인).

    R01-H4: 옛 첫 댓글 고정(limit=1, max_expand=0)을 걷어내고 기본 전체 수집(limit=None)으로
    호출한다. 사용자가 limit을 지정한 때만 그 수를 전달한다.
    로그인 창(AuthError) 및 경고·캡차·차단(FacebookBlockError)은 삼키지 않고 그대로 호출 측으로 올린다.
    그 밖의 보강 예외는 포스트 본문·미디어를 살리기 위해 fetch_failed로 degrade한다.
    """
    limit = _validate_limit(limit)
    if not comments:
        return None
    try:
        kwargs: dict = {"caption_snippet": caption_snippet, "limit": limit}
        if _visit is not None:
            kwargs["_visit"] = _visit
        return scrape.enrich_post_comments(ctx, permalink, **kwargs)
    except (auth.AuthError, scrape.FacebookBlockError):
        raise
    except Exception as e:  # 댓글 보강 자체가 예기치 않게 죽어도 포스트 전체는 살린다(인증·차단 실패 제외)
        _log.warning("댓글 보강 실패(포스트는 계속 진행) %s — %s",
                     scrape._redact(permalink), type(e).__name__)
        return {
            "comments": [],
            "comments_label": "fetch_failed",
            "comment_collection_mode": _comment_mode(limit),
        }


def _enrich_single_post(ctx, permalink: str, *, media_dir: str | Path | None,
                        deep: bool, with_video: bool, comments: bool,
                        limit: int | None, base: dict | None = None) -> dict:
    """단일 포스트/릴스의 이미지·영상·댓글 보강을 열린 페이지 1회 방문(_PostVisit)으로 수행해 병합한다."""
    visit = scrape._PostVisit(
        capture_video=with_video,
        video_filter=refetch_video._is_fb_video_cdn if with_video else None,
    )
    try:
        img = refetch_images.enrich_post_images(
            ctx, permalink, media_dir=media_dir, deep=deep, _visit=visit
        )
        vid = (
            refetch_video.enrich_post_videos(ctx, permalink, media_dir=media_dir, _visit=visit)
            if with_video
            else None
        )
        cmt = _maybe_fetch_comments(
            ctx,
            permalink,
            comments=comments,
            caption_snippet=img.get("text", "")[:80] or visit.collapsed_snippet,
            limit=limit,
            _visit=visit,
        )
        return _merge_enriched(permalink, base=base, img=img, vid=vid, cmt=cmt)
    finally:
        visit.close()


def fetch(url: str, *, media_dir: str | Path | None = None,
          auth_mode: str | None = None, profile_dir: str | Path | None = None,
          cookies_path: str | Path | None = None, browser_name: str = "firefox",
          headless: bool = True, with_video: bool = True, deep: bool = False,
          comments: bool = False, limit: int | None = None) -> dict:
    """단일 포스트 permalink → 정규화 JSON dict.

    인증 context를 열어 단일 페이지 방문으로 풀사이즈 이미지(T3) + 영상(T4) + 댓글(옵트인)을
    보강한 뒤 정규화한다. 프로필/페이지 URL이면 ValueError(전체 수집은 scrape_profile_normalized 사용).
    media_dir 지정 시 미디어 다운로드 + media_paths 채움.
    deep=True면 앨범 set 전체 확장(과수집 위험, 옵트인) — 기본은 포스트(article) 한정.
    comments=False(기본): 댓글 보강을 시도하지 않는다(meta.comment_collection_mode="not_requested").
    comments=True: 댓글 정렬('모든 댓글'), '댓글 더 보기', 접힌 답글을 더 나올 것이 없을 때까지
    펼쳐 수집한다. limit 지정 시 그 수만큼만 수집한다. 로그인·보안 확인·경고 화면이 뜨면 즉시 중단한다.
    """
    from playwright.sync_api import sync_playwright  # 지연 import(테스트성)

    limit = _validate_limit(limit)
    kind, _target = parse_url(url)
    if kind != "post":
        raise ValueError(
            "포스트 permalink가 필요합니다(프로필/페이지 전체는 scrape_profile_normalized 사용).")

    with _facebook_lock():
        with sync_playwright() as p:
            _log.info("인증 컨텍스트 여는 중(mode=%s, headless=%s)...", auth_mode or "auto", headless)
            ctx, browser = _open_auth(p, auth_mode=auth_mode, profile_dir=profile_dir,
                                      cookies_path=cookies_path, browser_name=browser_name,
                                      headless=headless)
            _log.info("인증 OK — 포스트 수집 시작 %s", scrape._redact(url))
            try:
                post = _enrich_single_post(
                    ctx, url, media_dir=media_dir, deep=deep,
                    with_video=with_video, comments=comments, limit=limit,
                )
            finally:
                try:
                    ctx.close()
                finally:
                    if browser is not None:
                        browser.close()
    return normalize(post, source=url)


def scrape_profile_normalized(target: str, *, media_dir: str | Path | None = None,
                              auth_mode: str | None = None,
                              profile_dir: str | Path | None = None,
                              cookies_path: str | Path | None = None,
                              browser_name: str = "firefox", headless: bool = True,
                              max_scrolls: int = 300, enrich: bool = True,
                              with_video: bool = True, deep: bool = False,
                              comments: bool = False,
                              limit: int | None = None) -> list[dict]:
    """프로필/페이지 타임라인 → 정규화 dict 배열.

    1) scrape.scrape_profile로 타임라인 순회(permalink·썸네일·영상 URL 수집).
    2) enrich=True면 각 permalink를 포스트당 1회 방문해 풀사이즈 이미지(T3)+영상(T4)+댓글을 보강.
    3) enrich=False이고 comments=True면 각 permalink의 댓글만 보강한다(limit 지정 시 그 수만큼,
       미지정 시 더 나올 것이 없을 때까지 전체 수집).
    4) per-post normalize(인증 실패 AuthError 및 경고·캡차 FacebookBlockError는 즉시 전파하고 그 밖의 단건 실패만 건너뜀).
    """
    from playwright.sync_api import sync_playwright  # 지연 import

    limit = _validate_limit(limit)
    with _facebook_lock():
        with sync_playwright() as p:
            ctx, browser = _open_auth(p, auth_mode=auth_mode, profile_dir=profile_dir,
                                      cookies_path=cookies_path, browser_name=browser_name,
                                      headless=headless)
            results: list[dict] = []
            try:
                posts = scrape.scrape_profile(ctx, target, media_dir=media_dir,
                                              max_scrolls=max_scrolls)
                for base in posts:
                    permalink = base.get("permalink")
                    try:
                        if enrich and permalink:
                            merged = _enrich_single_post(
                                ctx, permalink, media_dir=media_dir, deep=deep,
                                with_video=with_video, comments=comments,
                                limit=limit, base=base,
                            )
                        else:
                            cmt = (
                                _maybe_fetch_comments(ctx, permalink, comments=comments, limit=limit)
                                if permalink else None
                            )
                            merged = _merge_enriched(permalink or "", base=base, cmt=cmt)
                        results.append(normalize(merged, source=permalink or target))
                    except (auth.AuthError, scrape.FacebookBlockError):
                        raise
                    except Exception as e:  # 한 포스트 실패 → 로그 후 계속
                        _log.warning("포스트 정규화 실패 %s — %s",
                                     scrape._redact(permalink or ""), type(e).__name__)
            finally:
                try:
                    ctx.close()
                finally:
                    if browser is not None:
                        browser.close()
    _log.info("프로필 수집 완료 posts=%d", len(results))
    return results
