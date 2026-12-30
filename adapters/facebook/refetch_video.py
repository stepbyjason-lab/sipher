r"""
sipher-fb 영상 보강 — 자작 수집 도구 fb_video_refetch 골격 이식.

전략(보존): permalink 방문 → 비디오 lazy-load 트리거(스크롤/클릭) →
  Playwright `page.on('request')`로 .mp4/.m4s 네트워크 요청 가로채기 + DOM `<video>` 스캔
  → video id 기준 dedup → 인증 컨텍스트로 즉시 다운로드(CDN URL 만료 회피).

설계 변경점(배치 CLI → 라이브러리):
- jsonl/progress/쿠키관리/argparse/힌트필터 제거. 인증 context 주입형 "permalink 1건 → 영상" 변환.
- scrape.py 헬퍼(_redact·_ALLOWED_CDN_HOST·_atomic_write·resolve_target) 재사용(DRY).

견고성/보안 가드(9패턴 — scrape/refetch_images와 동일 기준, 원본 대비 신규 강화 표시 ★):
1. 입력검증: permalink는 facebook.com만(resolve_target). video URL은 video_id_from_url로 형태 검증.
2. _redact 로그.
3. ★크기상한(_MAX_VIDEO, content-length 사전 + body 사후) — 원본엔 상한 없음(메모리 고갈 위험).
4. ★원자적 쓰기(_atomic_write) — 원본은 직접 write_bytes(중단 시 부분파일).
5. ★호스트 화이트리스트(SSRF, _ALLOWED_CDN_HOST) — 다운로드 직전 재검사.
6. 로그레벨: 운영이슈=warning, 흔한실패=debug, 예외=type만(+exc_info debug).
7. per-video try/except — 한 영상 실패가 전체 중단 안 함.
8. fail-fast 정규식(video_id_from_url 단순 앵커).
9. 정직 라벨 video_label: network_capture(가장 확실) > dom_scan > none.

⚠️ 메모리: Playwright APIResponse.body()는 스트리밍 미지원 → 영상 전체를 메모리 적재.
  content-length로 사전 차단하되 헤더 누락 시 _MAX_VIDEO까지 메모리에 받은 뒤 사후 차단.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit
from typing import TYPE_CHECKING

from .refetch_images import _FOCUS_SCOPE_JS, _owner_token
from .scrape import (
    _ALLOWED_CDN_HOST,
    _PostVisit,
    _atomic_write,
    _is_reel_url,
    _redact,
    raise_if_login_required,
    resolve_target,
)

if TYPE_CHECKING:
    from playwright.sync_api import APIRequestContext, BrowserContext, Page

_log = logging.getLogger(__name__)

# FB 영상 URL path 마지막 segment(확장자 제외) = video id. fail-fast 앵커.
_VIDEO_ID_RE = re.compile(r"/([A-Za-z0-9_-]{20,})\.(?:mp4|m4s)")
_VIDEO_EXT_RE = re.compile(r"\.(?:mp4|m4s)(?:\?|$)")

_MAX_VIDEO = 300 << 20      # 300 MB 상한(피드 영상 실무 상한 — 메모리 보호)
_MIN_VIDEO_BYTES = 50_000   # 50KB 미만 = 실 영상 아님(에러/플레이스홀더)


def video_id_from_url(url: str) -> str | None:
    """FB 영상 URL → video id(확장자 제외 마지막 segment). 미매칭이면 None."""
    if not url:
        return None
    m = _VIDEO_ID_RE.search(url)
    return m.group(1) if m else None


def _is_fb_video_cdn(url: str) -> bool:
    """fbcdn 호스트 + .mp4/.m4s 확장자(네트워크 캡처 필터)."""
    return bool(url) and bool(_ALLOWED_CDN_HOST.match(url)) and bool(_VIDEO_EXT_RE.search(url))


def dedup_by_video_id(urls: list[str]) -> list[str]:
    """video id 기준 순서보존 dedup. id 없는 URL은 제외(다운로드 불가)."""
    out: list[str] = []
    seen: set[str] = set()
    for u in urls:
        vid = video_id_from_url(u)
        if not vid or vid in seen:
            continue
        seen.add(vid)
        out.append(u)
    return out


# R01-H3: 릴스는 DASH 조각으로 오고 잡힌 주소마다 바이트 범위가 붙는다(첫 조각은 1KB 안팎).
_BYTE_RANGE_KEYS = frozenset({"bytestart", "byteend"})
_QUALITY_RE = re.compile(r"_q(\d+)")


def _query_pairs(url: str) -> list[str]:
    q = urlsplit(url).query
    return q.split("&") if q else []


def _has_byte_range(url: str) -> bool:
    return any(p.partition("=")[0] in _BYTE_RANGE_KEYS for p in _query_pairs(url))


def _strip_byte_range(url: str) -> str:
    """바이트 범위 파라미터만 뗀다 — 서명(oh·oe 등) 나머지 쿼리는 글자 그대로 둔다."""
    s = urlsplit(url)
    kept = [p for p in _query_pairs(url) if p.partition("=")[0] not in _BYTE_RANGE_KEYS]
    return urlunsplit(s._replace(query="&".join(kept)))


def _efg_data(url: str) -> dict:
    """efg(base64 JSON)를 읽지 못하면 빈 dict를 반환한다."""
    for p in _query_pairs(url):
        k, _, v = p.partition("=")
        if k != "efg":
            continue
        raw = unquote(v)
        try:
            data = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        except ValueError:  # binascii.Error·UnicodeDecodeError·JSONDecodeError 모두 ValueError
            return {}
        return data if isinstance(data, dict) else {}
    return {}


def _vencode_tag(url: str) -> str:
    """efg의 vencode_tag. 못 읽으면 빈 문자열."""
    tag = _efg_data(url).get("vencode_tag")
    return tag if isinstance(tag, str) else ""


def select_download_urls(urls: list[str], final_url: str | None = None) -> list[str]:
    """받을 주소. 범위 없는 주소는 그대로, 범위 붙은 DASH 트랙은 범위를 뗀 영상 1·음성 1만.

    영상은 vencode_tag의 `_q<n>`이 가장 큰 트랙, 음성은 처음 잡힌 음성 트랙이다.
    """
    plain = [u for u in urls if not _has_byte_range(u)]
    match = re.fullmatch(r"/reel/(\d+)/?", urlsplit(final_url or "").path)
    reel_id = match.group(1) if match else None
    audio = video = None
    best = -1
    for u in urls:
        if not _has_byte_range(u):
            continue
        data = _efg_data(u)
        track_id = data.get("video_id")
        if reel_id is None or type(track_id) not in (int, str) or str(track_id) != reel_id:
            continue
        tag = data.get("vencode_tag")
        tag = tag if isinstance(tag, str) else ""
        if "audio" in tag:
            audio = audio or u
            continue
        m = _QUALITY_RE.search(tag)
        q = int(m.group(1)) if m else 0
        if q > best:
            best, video = q, u
    return plain + [_strip_byte_range(u) for u in (video, audio) if u]


def download_video(req: APIRequestContext, url: str, media_dir: Path,
                   *, timeout_ms: int = 120000) -> tuple[str | None, str]:
    """인증 컨텍스트로 영상 1건 다운로드 → (로컬경로 or None, status).

    SSRF 화이트리스트 → id 추출 → 재실행 skip → 크기상한(사전+사후) → 원자적 쓰기.
    status ∈ {cached, fetched, no_id, skip_host, http_err, req_err, tiny, too_large, write_fail}
    """
    if not _ALLOWED_CDN_HOST.match(url):
        _log.debug("영상 호스트 비허용 — skip: %s", _redact(url))
        return None, "skip_host"
    vid = video_id_from_url(url)
    if not vid:
        _log.debug("영상 id 추출 실패 — skip: %s", _redact(url))
        return None, "no_id"

    out = media_dir / f"fb_vid_{vid}.mp4"
    if out.exists() and out.stat().st_size > _MIN_VIDEO_BYTES:
        return str(out), "cached"

    try:
        resp = req.get(url, timeout=timeout_ms)
    except Exception as exc:  # 네트워크/타임아웃 — URL 섞일 수 있어 type만
        _log.warning("영상 요청 실패 %s — %s", _redact(url), type(exc).__name__)
        _log.debug("영상 요청 예외 상세", exc_info=True)
        return None, "req_err"
    if resp.status != 200:
        _log.debug("영상 HTTP %s — skip %s", resp.status, _redact(url))
        return None, "http_err"
    clen = resp.headers.get("content-length")
    if clen and clen.isdigit() and int(clen) > _MAX_VIDEO:  # 사전 차단(메모리 적재 전)
        _log.warning("영상 크기상한 초과(content-length=%s) — skip %s", clen, _redact(url))
        return None, "too_large"
    try:
        body = resp.body()
    except Exception as exc:
        _log.warning("영상 본문 읽기 실패 %s — %s", _redact(url), type(exc).__name__)
        _log.debug("영상 본문 예외 상세", exc_info=True)
        return None, "req_err"
    if len(body) < _MIN_VIDEO_BYTES:
        _log.debug("영상 본문 과소(%dB) — skip %s", len(body), _redact(url))
        return None, "tiny"
    if len(body) > _MAX_VIDEO:  # content-length 누락 대비 사후 방어
        _log.warning("영상 크기상한 초과(%dB) — skip %s", len(body), _redact(url))
        return None, "too_large"
    if not _atomic_write(out, body):
        return None, "write_fail"
    return str(out), "fetched"


# ---- DOM 트리거/스캔 (best-effort 브라우저) ----

def trigger_video_load(page: Page) -> None:
    """비디오 lazy-load 유발 — 영역 스크롤 + 첫 video 클릭. best-effort."""
    try:
        page.evaluate(r"""() => {
            const sels = ['video', '[role="button"][aria-label*="재생"]',
                          '[role="button"][aria-label*="Play"]', '[data-video-id]'];
            for (const s of sels)
                document.querySelectorAll(s).forEach(el => {
                    try { el.scrollIntoView({block:'center'}); } catch(e){}
                });
        }""")
        page.wait_for_timeout(1500)
        try:
            v = page.locator("video").first
            if v.count() > 0:
                v.click(timeout=2000, force=True)
                page.wait_for_timeout(1500)
        except Exception as exc:
            _log.debug("video 클릭 트리거 실패(계속) — %s", type(exc).__name__)
    except Exception as exc:
        _log.debug("video lazy-load 트리거 실패 — %s", type(exc).__name__)


def scan_dom_videos(page: Page) -> list[str]:
    """DOM `<video src>` / `<source src>` 스캔(백업 경로)."""
    try:
        return page.evaluate(r"""() => {
            const out = [];
            document.querySelectorAll('video').forEach(v => {
                if (v.src) out.push(v.src);
                v.querySelectorAll('source').forEach(s => { if (s.src) out.push(s.src); });
            });
            return [...new Set(out)];
        }""") or []
    except Exception as exc:
        _log.debug("DOM video 스캔 실패 — %s", type(exc).__name__)
        return []


def count_post_videos(page: Page, owner_token: str | None) -> int | None:
    """포커스 글 article 자신의 `<video>` 수. 포커스를 못 찾으면 None(모름).

    R01-H1: scan_dom_videos는 document 전체를 훑어 추천·다음 릴스까지 센다. 포커스 글은
    먼저 대화상자([role=dialog]) 안에서 다른 article에 들지 않은 첫 article — 공유 링크가 글을
    홈 피드 위 대화상자로 띄우고, 그 글의 byline은 글 주인 토큰과 안 맞을 수 있다(그룹 주소·별명).
    없으면 이미지 보강과 같은 규칙(_FOCUS_SCOPE_JS, 작성자=owner_token)을 쓰되 폴백 범위(전체
    article)는 세지 않는다 — 폴백 범위의 개수가 바로 페이지 전체 과대 계수다.
    두 경로 모두 가장 가까운 article이 포커스 글 자신인 `<video>`만 센다 — 포커스 안에 중첩된
    다른 article(댓글 등)의 영상은 게시물 영상이 아니다.
    """
    try:
        res = page.evaluate(
            "(ownerToken) => {"
            "const ownVideos=(f)=>[...f.querySelectorAll('video')]"
            ".filter(v=>v.closest('div[role=\"article\"]')===f).length;"
            "{const dlgFocus=[...document.querySelectorAll('[role=\"dialog\"] div[role=\"article\"]')]"
            ".find(d=>!(d.parentElement&&d.parentElement.closest('div[role=\"article\"]')));"
            "if(dlgFocus)return {matched: true, count: ownVideos(dlgFocus)};}"
            + _FOCUS_SCOPE_JS
            + "return {matched: !!focus, count: focus ? ownVideos(focus) : 0}; }",
            owner_token)
    except Exception as exc:
        _log.debug("포커스 글 video 계수 실패 — %s", type(exc).__name__)
        return None
    if isinstance(res, dict) and res.get("matched") and isinstance(res.get("count"), int):
        return res["count"]
    return None


def enrich_post_videos(ctx: BrowserContext, permalink: str, *,
                       media_dir: str | Path | None = None,
                       _visit: _PostVisit | None = None) -> dict:
    """permalink 1건 → 영상 보강 결과 dict.

    네트워크 캡처(.mp4/.m4s, fbcdn)와 DOM 스캔을 합쳐 video id로 dedup,
    media_dir 지정 시 즉시 다운로드. 캡처 URL은 DOM보다 우선(라벨 network_capture).
    _visit에 열린 페이지가 있으면 재방문(goto) 없이 초기 캡처 목록을 이어받아 트리거·스캔한다.
    반환: {permalink, final_url, video_urls, local_videos, video_label, video_count, post_video_count}.
    video_count는 페이지 전체 계수, post_video_count는 포커스 글 안 `<video>` 수(R01-H1, 모르면 None).
    final_url은 영상 트리거 전 page.url(공유 링크가 리다이렉트된 주소)이다.
    """
    url = resolve_target(permalink)  # facebook.com 외 거부
    media: Path | None = None
    if media_dir is not None:
        media = Path(media_dir)
        media.mkdir(parents=True, exist_ok=True)

    owns_page = _visit is None or _visit.page is None
    page = ctx.new_page() if owns_page else _visit.page
    assert page is not None
    reused = False
    if not owns_page and _visit is not None:
        raise_if_login_required(page)
        reused = _visit.can_reuse_page()

    captured: list[str] = _visit.captured_videos if (_visit is not None and not owns_page) else []
    local_listener = None

    if owns_page:
        def on_request(req) -> None:  # noqa: ANN001 (playwright Request)
            u = getattr(req, "url", "")
            if _is_fb_video_cdn(u):
                captured.append(u)

        local_listener = on_request
        page.on("request", on_request)
    elif _visit is not None:
        _visit.attach_video_capture(page)

    dom_videos: list[str] = []
    final_url: str | None = None
    post_video_count: int | None = None
    _log.info(
        "영상 보강 시작 — %s %s",
        "열린 페이지 재사용·네트워크 캡처" if reused else "페이지 로딩·네트워크 캡처",
        _redact(url),
    )
    try:
        if not reused:
            if _visit is not None:
                captured.clear()
            target_url = (_visit.final_url if (_visit is not None and _visit.final_url) else None) or url
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            wait_sel = (
                'div[role="complementary"], div[role="main"]'
                if (_is_reel_url(page.url) or _is_reel_url(target_url))
                else 'div[role="article"]'
            )
            try:
                page.wait_for_selector(wait_sel, timeout=8000)
            except Exception:
                _log.debug("article 미로딩(계속) %s", _redact(url))
            page.wait_for_timeout(800)
            if _visit is not None:
                raise_if_login_required(page)
                _visit.bind_loaded_page(page)
        # 트리거가 사진·영상을 눌러 주소를 사진 뷰어(/photo/?fbid=…)로 바꿀 수 있다 — 글 주인
        # 토큰과 final_url은 그 전에 읽는다. 계수는 <video>가 늦게 그려지므로 트리거·스캔 뒤다.
        final_url = (_visit.final_url if (_visit is not None and reused and _visit.final_url) else None) or page.url
        owner = _owner_token(final_url)
        trigger_video_load(page)
        page.wait_for_timeout(2000)  # 비디오 로드·게시물 체류 시간 확보
        if _visit is not None:
            raise_if_login_required(page)
        dom_videos = scan_dom_videos(page)
        post_video_count = count_post_videos(page, owner)
        _log.info("포커스 글 영상 수=%s (글 주인=%s)",
                  "미상" if post_video_count is None else post_video_count, owner or "미상")
    finally:
        if local_listener is not None:
            try:
                page.remove_listener("request", local_listener)
            except Exception as exc:
                _log.debug("listener 제거 실패 — %s", type(exc).__name__)
        elif _visit is not None:
            _visit.detach_video_capture()
        if owns_page:
            try:
                page.close()
            except Exception as exc:
                _log.debug("page.close 실패 — %s", type(exc).__name__)

    # 캡처(네트워크) 우선 → DOM 백업. id 기준 dedup.
    video_urls = dedup_by_video_id(captured + dom_videos)
    captured_ids = {video_id_from_url(u) for u in captured}
    label = "none"
    if video_urls:
        label = "network_capture" if any(video_id_from_url(u) in captured_ids for u in video_urls) else "dom_scan"

    selected = select_download_urls(video_urls, final_url)
    local_videos: list[str] = []
    if media is not None and video_urls:
        ok = fail = 0
        for u in selected:
            sp, status = download_video(ctx.request, u, media)
            if sp:
                local_videos.append(sp)
                ok += 1
            else:
                fail += 1
        if fail:
            _log.warning("영상 %d/%d 다운로드 실패 %s", fail, ok + fail, _redact(url))

    if not video_urls:
        # 영상 없는 포스트일 수도, lazy-load 실패/로그인월/DOM변경일 수도 — 조용한 빈 반환 금지
        _log.info("영상 0건 — 영상 없는 포스트이거나 lazy-load 미발생/접근차단일 수 있음 %s",
                  _redact(url))
    _log.info("영상 보강 완료 urls=%d local=%d label=%s %s",
              len(video_urls), len(local_videos), label, _redact(url))
    return {
        "permalink": permalink,
        "final_url": final_url,
        "video_urls": video_urls,
        "local_videos": local_videos,
        "video_label": label,
        "video_count": len(video_urls),
        "post_video_count": post_video_count,
    }
