r"""
sipher-instagram 어댑터 — 독립 도구(패키지). pip 라이브러리 직접 호출(벤더링 아님).

공개 API: `fetch(url) -> 정규화 JSON dict` (sipher 라우터/단독 CLI 공용).
sipher 내부를 import 하지 않는 깨끗한 경계(threads/naver_blog와 동일 원칙).

정규화 스키마: { source, platform, body_text, comments[], ocr_text[], transcript, media_paths[], meta }
설계: docs/00-overview.md. round-09 contract(.handoff/rounds/round-09-sns-adapters-contract.md),
round-10 정정(.handoff/rounds/round-10-absorb-web-contract.md §④).

**로그인 세션 필수 (round-10 정정).** round-09는 "익명 우선"으로 설계됐으나,
round-09/round-10 두 라운드에 걸친 실측(instaloader 4.15.1, 2026-07-02)이 일관되게
보여준 사실은: **IG 서버가 익명 graphql/query 요청을 거의 항상 403 Forbidden으로
차단한다**(instaloader GitHub #2682/#2678, 2026-03~04 활성 이슈 — 우리 설치 버전과
동일 증상, 우연한 일회성 장애가 아니라 IG 측 anti-scraping 정책의 현재 상태로 판단).
즉 "익명 우선"은 설계 의도였을 뿐 실제로는 **거의 항상 실패하는 경로**였다 — 이
docstring은 그 실측을 반영해 "로그인 세션이 사실상 필수"로 재포지셔닝한다.

이 어댑터는 그 사실을 은폐하지 않는다 — 익명 접근이 403으로 막히면 명확한
`InstagramAccessError`(RuntimeError 서브클래스)로 "로그인 세션 필요 — session_file
지정 또는 브라우저 프로필 쿠키 필요"를 안내한다(빈 결과를 성공처럼 반환하지 않음).
댓글만 막힌 경우는 `meta.comments_label`로 정직 degrade한다. 로그인 세션 opt-in
(`session_file`)은 인터페이스만 열어둔다 — 실계정 로그인 라이브 검증은 이번
스코프 밖(Pre-Action Documentation Rule 대상 — 사용자 자격증명, round-10 §④ 명시).
쿠키 재사용 경로 노트는 docs/00-overview.md §9 참조.

instaloader는 fetch 실행 시에만 필요 — parse_url/normalize는 instaloader 없이도
import·단위 테스트 가능(threads의 playwright 지연 임포트와 동일 원칙).
"""
from __future__ import annotations

from html.parser import HTMLParser
import json
import logging
import os
import re
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

__all__ = ["fetch", "parse_url", "normalize", "InstagramAccessError"]

from core import paths as _paths

_log = logging.getLogger(__name__)
_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
_ROOT = _DEFAULT_ROOT  # 테스트가 임시 루트로 교체할 때만 변경


def _login_path(key: str) -> Path | None:
    """로그인 파일 경로 — `core.paths.login_path()` 단일 정본을 사용한다."""
    return _paths.login_path(key, root=_ROOT, force_root=(_ROOT != _DEFAULT_ROOT))

MediaLabel = Literal["none", "downloaded", "partially_downloaded", "download_failed"]
CommentsLabel = Literal["not_requested", "collected", "login_required", "fetch_failed"]
# round-B: comments=True의 의미를 "가능한 댓글 수집"에서 "첫 댓글 1개만 수집"으로
# 축소한다(.handoff/rounds/round-B-first-comment-mode-contract.md). comments_label은
# 기존 의미를 유지(성공/실패/권한 판정) — comment_collection_mode가 "정책상 몇 개를
# 시도했는가"를 별도로 정직하게 표시한다.
CommentCollectionMode = Literal["not_requested", "first_only"]
# round-10 Post-Review Fix(P2): 로그인 세션(session_file 지정) 사용 중 실패해도
# "anonymous_blocked"로 고정돼 있어 호출자가 "익명이라 차단됐다"고 오판할 수 있던
# 문제(round-10 독립 리뷰 P2). "session_failed"를 추가해 익명 차단과 로그인 세션
# 실패(세션 만료 등)를 구조화된 라벨 레벨에서 구분한다.
AccessLabel = Literal["ok", "anonymous_blocked", "session_failed"]

# R09-H2: 11-07 세션 요청이 `400 feedback_required`(spam)를 받고도 멈추지 않아 계정이
# 임시 잠겼다. 세션 요청이 계정 경고를 받으면 이 파일을 남기고 멈추며, 파일이 있으면
# 세션 요청을 네트워크 전에 거절한다. 시간이 지나도 풀지 않는다 — 사용자가 지운다.
_DEFAULT_ACCOUNT_LOCK = _DEFAULT_ROOT / ".sipher-auth" / _paths.ACCOUNT_WARNING_LOCK_NAME
_ACCOUNT_LOCK = _DEFAULT_ACCOUNT_LOCK  # 테스트가 임시 경로로 교체할 때만 변경
_ACCOUNT_WARNING = re.compile(
    r"(?<![a-z0-9])(?:feedback_required|spam|checkpoint|challenge|login"
    r"|too many requests|429(?![0-9]))",
    re.IGNORECASE,
)
_UNLOCK_HINT = "사용자가 계정 상태를 확인한 뒤 이 파일을 지우면 풀립니다"


def _account_lock_write_path() -> Path:
    if _ACCOUNT_LOCK != _DEFAULT_ACCOUNT_LOCK:
        return _ACCOUNT_LOCK
    return _paths.account_warning_lock_path()


def _account_lock_check_paths() -> tuple[Path, ...]:
    if _ACCOUNT_LOCK != _DEFAULT_ACCOUNT_LOCK:
        return (_ACCOUNT_LOCK,)
    return _paths.account_warning_lock_candidates(root=_ROOT, force_root=(_ROOT != _DEFAULT_ROOT))


def _check_account_lock() -> None:
    """잠금 파일이 있으면(홈·저장소 양쪽 검사) 세션 요청을 내보내기 전에 거절한다."""
    found = next((p for p in _account_lock_check_paths() if p.exists()), None)
    if found is None:
        return
    try:
        detail = found.read_text(encoding="utf-8").strip()
    except OSError as e:
        detail = f"(잠금 파일 읽기 실패: {e})"
    raise InstagramAccessError(
        f"instagram: 계정 경고 잠금 중이라 요청하지 않았습니다 — {found}\n"
        f"{detail}\n{_UNLOCK_HINT}.",
        access_label="session_failed",
    )


def _stop_if_account_warning(e: BaseException) -> None:
    """세션 요청 예외가 계정 경고면 홈 잠금 파일을 남기고 멈춘다. 아니면 아무것도 안 한다."""
    if isinstance(e, InstagramAccessError):
        raise e  # 응답 경계에서 이미 만든 잠금·원인·중단을 그대로 보존한다.
    cause = f"{type(e).__name__}: {e}"
    if not _ACCOUNT_WARNING.search(cause):
        return
    cause = cause[:300]
    lock_path = _account_lock_write_path()
    written = ""
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path.write_text(
            f"{datetime.now(timezone.utc).isoformat()}\n{cause}\n{_UNLOCK_HINT}.\n",
            encoding="utf-8",
        )
    except OSError as w:  # 잠금을 못 남겨도 멈추는 것은 그대로다
        written = f" (잠금 파일 쓰기 실패: {w})"
    raise InstagramAccessError(
        f"instagram: 계정 경고를 받아 멈췄습니다 — {cause}\n"
        f"잠금 파일: {lock_path}{written}\n{_UNLOCK_HINT}.",
        access_label="session_failed",
    ) from e


_WARNING_PATH = re.compile(r"/(?:accounts/login|challenge|checkpoint)(?:/|$)", re.I)
_META_REFRESH_URL = re.compile(r"url\s*=\s*['\"]?([^'\";\s]+)", re.I)
_FB_DTSG_TOKEN = re.compile(r'"DTSGInitialData",\[\],\{[^{}]*"token":"([^"]+)"')
_STRICT_JSON_WARNING = re.compile(
    r"(?<![a-z0-9])(?:feedback_required|checkpoint_required|challenge_required|login_required)",
    re.I,
)
_HTML_TITLE_WARNING_PATTERNS = (
    (re.compile(r"^\s*(?:checkpoint|계정\s*확인)(?:\s*[•|\-—:·]|$)", re.I), "checkpoint"),
    (re.compile(r"^\s*(?:challenge|security\s+check|보안\s*확인|본인\s*확인)(?:\s*[•|\-—:·]|$)", re.I), "challenge"),
    (re.compile(r"^\s*(?:log\s*in|sign\s*in|로그인)(?:\s*[•|\-—:·]|$)", re.I), "login"),
    (
        re.compile(
            r"(?:help\s+us\s+confirm\s+it['’]s\s+you|confirm\s+your\s+identity"
            r"|account\s+(?:has\s+been\s+|is\s+)?(?:temporarily\s+)?(?:locked|suspended|disabled)"
            r"|we\s+suspended\s+your\s+account"
            r"|계정이\s*(?:일시적으로\s*)?(?:잠겼|정지|비활성화|제한))",
            re.I,
        ),
        "checkpoint",
    ),
)
_HTML_TEXT_WARNING_PATTERNS = (
    (
        re.compile(
            r"\bfeedback_required\b|we\s+restrict\s+certain\s+activity"
            r"|action\s+blocked|temporarily\s+blocked"
            r"|특정\s*활동을\s*제한|작업이\s*차단|일시적으로\s*차단",
            re.I,
        ),
        "feedback_required",
    ),
    (
        re.compile(
            r"\bcheckpoint_required\b|help\s+us\s+confirm\s+it['’]s\s+you|confirm\s+it['’]s\s+you"
            r"|we\s+detected\s+unusual\s+activity|unusual\s+login\s+attempt|suspicious\s+activity"
            r"|your\s+account\s+has\s+been\s+(?:temporarily\s+)?(?:locked|suspended|disabled|restricted)"
            r"|account\s+is\s+temporarily\s+locked|we\s+suspended\s+your\s+account|verify\s+your\s+account"
            r"|계정이\s*(?:일시적으로\s*)?(?:잠겼|정지|비활성화|제한)|비정상적인\s*활동|의심스러운\s*로그인|본인(?:임을)?\s*확인",
            re.I,
        ),
        "checkpoint",
    ),
    (
        re.compile(
            r"\bchallenge_required\b|complete\s+a\s+security\s+check"
            r"|enter\s+the\s+security\s+code|보안\s*확인",
            re.I,
        ),
        "challenge",
    ),
    (
        re.compile(
            r"\blogin_required\b|(?:please\s+)?(?:log|sign)\s+in\s+to\s+continue"
            r"|log\s+into\s+instagram|log\s+in\s+to\s+see\s+photos\s+and\s+videos"
            r"|you['’]ve\s+been\s+logged\s+out|로그인하여\s*계속|계속하려면\s*로그인|이\s*페이지를\s*보려면\s*로그인",
            re.I,
        ),
        "login",
    ),
)
_IGNORED_HTML_TAGS = frozenset({"script", "style", "template", "noscript"})
_MAX_EMBEDDED_JSON_NODES = 20_000


def _warning_from_path(url: str) -> str:
    path = urlsplit(url or "").path
    if _WARNING_PATH.match(path):
        return "login" if path.lower().startswith("/accounts/login") else path.split("/")[1].lower()
    return ""


def _match_warning_patterns(text: str, patterns) -> str:
    for pattern, token in patterns:
        if pattern.search(text):
            return token
    return ""


def _warning_from_json_dict(data: dict) -> str:
    if data.get("spam") is True:
        return "spam"
    if data.get("challenge") or data.get("checkpoint_url"):
        return "challenge" if data.get("challenge") else "checkpoint"
    match = _ACCOUNT_WARNING.search(f"{data.get('message', '')} {data.get('error_type', '')}")
    return match.group() if match else ""


def _warning_from_embedded_json(raw: str) -> str:
    try:
        root = json.loads(raw)
    except ValueError:
        return ""
    stack = [root]
    visited = 0
    while stack and visited < _MAX_EMBEDDED_JSON_NODES:
        node = stack.pop()
        visited += 1
        if isinstance(node, dict):
            if node.get("spam") is True:
                return "spam"
            checkpoint_url = node.get("checkpoint_url")
            if isinstance(checkpoint_url, str) and checkpoint_url.strip():
                return "checkpoint"
            challenge = node.get("challenge")
            if isinstance(challenge, dict) and any(
                challenge.get(k) for k in ("url", "api_path", "challenge_context")
            ):
                return "challenge"
            error_type = node.get("error_type")
            if isinstance(error_type, str):
                match = _ACCOUNT_WARNING.search(error_type)
                if match:
                    return match.group().lower()
            message = node.get("message")
            if node.get("status") == "fail":
                match = _ACCOUNT_WARNING.search(f"{message or ''} {error_type or ''}")
                if match:
                    return match.group().lower()
            if isinstance(message, str):
                match = _STRICT_JSON_WARNING.search(message)
                if match:
                    return match.group().lower()
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return ""


class _HTMLWarningParser(HTMLParser):
    """HTTP 200 HTML에서 구조적 경고·로그인 강제 신호만 추출한다(스크립트 내 일반 단어 오탐 방지)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.warning = ""
        self.title_parts: list[str] = []
        self.og_titles: list[str] = []
        self.json_scripts: list[str] = []
        self.visible_parts: list[str] = []
        self.has_password_in_form = False
        self._in_title = False
        self._form_depth = 0
        self._ignored_depth = 0
        self._json_script_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            http_equiv = attr_map.get("http-equiv", "").strip().lower()
            content = attr_map.get("content", "")
            if http_equiv == "refresh" and not self.warning:
                m = _META_REFRESH_URL.search(content)
                if m:
                    self.warning = _warning_from_path(m.group(1))
            elif attr_map.get("property", "").strip().lower() == "og:title" or attr_map.get("name", "").strip().lower() == "title":
                self.og_titles.append(content)
        elif tag == "form":
            self._form_depth += 1
            if not self.warning:
                self.warning = _warning_from_path(attr_map.get("action", ""))
        elif tag == "input" and self._form_depth > 0:
            if attr_map.get("type", "").strip().lower() == "password":
                self.has_password_in_form = True
        elif tag == "title" and self._ignored_depth == 0:
            self._in_title = True
        elif tag in _IGNORED_HTML_TAGS:
            self._ignored_depth += 1
            if tag == "script" and self._ignored_depth == 1:
                ctype = attr_map.get("type", "").split(";", 1)[0].strip().lower()
                if ctype == "application/json":
                    self._json_script_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "form" and self._form_depth > 0:
            self._form_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in _IGNORED_HTML_TAGS and self._ignored_depth > 0:
            if tag == "script" and self._ignored_depth == 1 and self._json_script_parts is not None:
                self.json_scripts.append("".join(self._json_script_parts))
                self._json_script_parts = None
            self._ignored_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._json_script_parts is not None:
            self._json_script_parts.append(data)
        elif self._in_title:
            self.title_parts.append(data)
        elif self._ignored_depth == 0 and data.strip():
            self.visible_parts.append(data)


def _decode_response_text(response) -> str:
    content_type = response.headers.get("Content-Type", "")
    raw = getattr(response, "content", None)
    if isinstance(raw, (bytes, bytearray)):
        # charset 없는 text/html UTF-8 본문을 requests가 ISO-8859-1로 깨뜨리지 않게 방어한다.
        if "charset=" not in content_type.lower():
            return raw.decode("utf-8", errors="replace")
        return response.text
    text = getattr(response, "text", "")
    return text if isinstance(text, str) else ""


def _html_account_warning(response) -> str:
    content_type = response.headers.get("Content-Type", "").lower()
    html = _decode_response_text(response)
    if not html:
        return ""
    stripped_head = html.lstrip()[:64].lower()
    if "html" not in content_type and not stripped_head.startswith(("<!doctype html", "<html")):
        return ""

    parser = _HTMLWarningParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass

    if parser.warning:
        return parser.warning
    for candidate in ("".join(parser.title_parts), *parser.og_titles):
        token = _match_warning_patterns(" ".join(candidate.split()), _HTML_TITLE_WARNING_PATTERNS)
        if token:
            return token
    visible = " ".join(" ".join(parser.visible_parts).split())
    if visible:
        token = _match_warning_patterns(visible, _HTML_TEXT_WARNING_PATTERNS)
        if token:
            return token
    for script_body in parser.json_scripts:
        token = _warning_from_embedded_json(script_body)
        if token:
            return token
    # 로그인 셸 토큰(fb_dtsg)이 없는 비밀번호 입력 폼만 로그인 강제로 본다.
    if parser.has_password_in_form and not _FB_DTSG_TOKEN.search(html):
        return "login"
    return ""


def _guard_session_responses(context) -> None:
    """원 세션·복사 세션의 응답을 재시도·리다이렉트·정보 소실 전에 검사한다.

    참고: instaloader 4.16.1은 로그인 세션 포스트 조회 시 GET / → POST /api/graphql
    최소 2회 요청을 보낸다.
    """
    stopped = None

    def check_response(response, **kwargs):
        nonlocal stopped
        warning = "429 Too Many Requests" if response.status_code == 429 else ""
        for url in (response.url, response.headers.get("Location", "")):
            found = _warning_from_path(url)
            if found:
                warning = found
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict):
            found = _warning_from_json_dict(data)
            if found:
                warning = found
        elif not warning:
            warning = _html_account_warning(response)
        if warning:
            try:
                # 본문·URL·쿠키 값 대신 확인된 경고 신호만 잠금에 남긴다.
                _stop_if_account_warning(RuntimeError(f"Instagram 응답: {warning}"))
            except InstagramAccessError as e:
                stopped = e
                raise
        return response

    def watch(session):
        if check_response not in session.hooks["response"]:
            session.hooks["response"].append(check_response)

    get_json = context.get_json

    def guarded_get_json(*args, **kwargs):
        if stopped is not None:
            raise stopped
        session = kwargs.get("session") or (args[3] if len(args) > 3 else None)
        watch(session if session is not None else context._session)
        return get_json(*args, **kwargs)

    # CSRF 보충 GET은 get_json 밖에서 원 세션으로 나간다.
    watch(context._session)
    # instaloader.copy_session은 hooks를 복사하지 않는다. GraphQL/iPhone의 실제
    # 복사 세션이 get_json에 들어올 때 같은 감시를 연결한다(다른 컨텍스트는 그대로).
    context.get_json = guarded_get_json


class InstagramAccessError(RuntimeError):
    """IG 포스트 조회 실패 시 발생 — round-10 §④ 정정(round-09 P2 팔로우업).

    round-09에서는 `meta.ig_access_label`로 상위 계층이 접근 상태를 판별하게
    설계했으나, 실패 경로가 예외로 즉시 튀는 구조라 `meta` 자체가 반환되지
    않아 그 라벨이 항상 죽어있었다(round-09 리뷰 P2). 이 예외 클래스가 그
    간극을 메운다 — `access_label` 속성으로 상위 계층이 `except
    InstagramAccessError as e: e.access_label`로 실제 접근 상태를 판별할 수
    있다. 일반 `except RuntimeError`로도 그대로 잡히므로(서브클래스) 기존
    호출자(threads 패턴을 따르는 `RuntimeError` catch)와 호환된다.
    """

    def __init__(self, message: str, *, access_label: AccessLabel):
        super().__init__(message)
        self.access_label: AccessLabel = access_label


# instagram.com 만 허용(SSRF·인자 인젝션 방어). /p/, /reel/, /tv/ 3종 경로가 모두
# 동일한 shortcode 스킴을 쓴다(instaloader Post.from_shortcode가 셋 다 처리).
_HOST = re.compile(r"^(?:https?://)?(?:www\.)?instagram\.com/", re.I)
_POST_PATH = re.compile(r"/(?:p|reel|tv)/(?P<code>[A-Za-z0-9_-]+)", re.I)

# 미디어(이미지/영상) 다운로드 상한 — 자원 고갈 차단(naver_blog와 동일 값).
_MAX_MEDIA_BYTES = 300 << 20


def parse_url(url: str) -> str:
    """IG 포스트/릴스/IGTV URL → shortcode. 실패 시 ValueError.

    호스트를 instagram.com으로 제한(SSRF 방어)하고, /p/<code>, /reel/<code>,
    /tv/<code> 경로만 통과시킨다. 프로필/홈/스토리 URL(code 없음)은 거부한다
    (threads parse_url과 동일 패턴 — docs/00-overview.md §비목표).
    """
    if not isinstance(url, str):
        raise ValueError("URL은 문자열이어야 합니다")
    s = url.strip()
    if len(s) > 2048:
        raise ValueError("URL이 너무 깁니다")
    if not _HOST.match(s):
        raise ValueError(f"Instagram URL이 아닙니다: {s.split('?', 1)[0]!r}")
    m = _POST_PATH.search(s)
    if not m:
        raise ValueError(
            f"포스트 shortcode를 찾을 수 없습니다(예: /p/ABC123/, /reel/ABC123/): "
            f"{s.split('?', 1)[0]!r}"
        )
    code = m.group("code")
    if ".." in code:
        raise ValueError(f"올바르지 않은 shortcode입니다: {code!r}")
    return code


def _build_context(session_file: str | Path | None):
    """instaloader.InstaloaderContext 준비. session_file 미지정 시 익명 컨텍스트.

    지연 임포트 — fetch 호출 전에는 instaloader 의존성이 필요 없다.
    """
    import instaloader

    session_file = session_file or _login_path("INSTAGRAM_SESSION_FILE")  # 인자가 우선
    L = instaloader.Instaloader(
        download_pictures=False,
        download_videos=False,
        download_video_thumbnails=False,
        download_geotags=False,
        download_comments=False,
        save_metadata=False,
        compress_json=False,
        # R09-H2: 세션이면 429를 재시도하지 않고 첫 응답에서 멈춘다
        fatal_status_codes=[429] if session_file else None,
    )
    if session_file:
        session_path = Path(session_file)
        if not session_path.is_file():
            raise ValueError(f"session_file이 존재하지 않습니다: {session_path}")
        # instaloader 세션 파일명은 관례상 "session-<username>" — 파일명에서
        # username을 복원할 수 없는 경우를 대비해 stem 전체를 넘기고 실패 시
        # 사용자에게 명확한 에러를 올린다(로그인 세션 실계정 테스트는 스코프 밖이라
        # 여기서는 인터페이스만 정확히 제공한다).
        username = session_path.name.split("session-", 1)[-1] or session_path.stem
        try:
            L.load_session_from_file(username, str(session_path))
        except Exception as e:  # instaloader가 다양한 예외를 던짐 — 정직하게 감싸서 재발생
            raise RuntimeError(f"instagram: session_file 로드 실패({session_path}): {e}") from e
        _guard_session_responses(L.context)
    return L, instaloader


# ── doc_id 사망 대비 폴백 경로 (2026-09-07 실측) ────────────────────────────
#
# instaloader 4.15.1이 박아둔 persisted query id(`doc_id=8845758582119845`)가 IG
# 서버에서 죽었다 — 응답이 `{"errors":[{"message":"execution error",
# "severity":"CRITICAL"}], "data":null}`이라 라이브러리가 그 None을 subscript해
# TypeError로 leak한다(아래 fetch()의 `except TypeError` 분기가 잡던 그 증상이며,
# 이번에는 익명이 아니라 **유효한 로그인 세션에서도** 재현된다).
#
# 4.15.3이 doc_id를 새 값 둘(`27128499623469141`·`27234427476213202`)로 갈았지만
# 같은 세션에서 그 둘도 동일하게 죽어 있었다 — 설치 없이 sdist를 받아 값을 대조한
# 뒤 라이브로 직접 때려 확인했다. 즉 업그레이드는 해법이 아니고, Meta가 이 값을
# 계속 회전시키는 한 같은 자리에서 반복해 깨진다.
#
# 그래서 doc_id에 의존하지 않는 `api/v1/media/<media_id>/info/`를 폴백으로 둔다.
# 이건 우리가 새로 판 길이 아니다 — **instaloader가 이미 쓰는 경로**다
# (`Post._iphone_struct`가 같은 엔드포인트를 부르고, `Post.from_iphone_struct`가 그
# 응답을 진짜 `Post`로 바꿔준다). 다만 라이브러리는 이것을 주경로로 쓰지 않는데,
# 이유가 둘이다 — ⓐ 로그인 세션이 있어야만 쓸 수 있고(익명 기본 경로가 될 수 없다)
# ⓑ `'iphone'` 레이트 버킷이 GraphQL(660초 창)보다 훨씬 빡빡한 **1800초 창**이라
# 남용하면 30분씩 잠긴다. 그래서 여기서도 **주경로가 아니라 doc_id가 죽었을 때의
# 구제**로만 쓰고, 호출은 반드시 `get_iphone_json`을 거쳐 그 레이트 제어를 받는다.
# shortcode→media_id는 base64 알파벳 자리올림이라 네트워크 호출조차 없다.
_SHORTCODE_ALPHABET = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)


def shortcode_to_media_id(code: str) -> int:
    """IG shortcode → media id(순수 함수, 네트워크 없음).

    shortcode는 media id를 base64 계열 알파벳으로 적은 것이라 자리올림으로 되돌린다.
    `parse_url`이 이미 문자 집합을 검증하지만, 이 함수를 직접 부르는 경우를 위해
    알파벳 밖 문자는 `ValueError`로 명확히 거절한다(조용히 잘못된 id를 만들지 않는다).
    """
    n = 0
    for ch in code:
        try:
            n = n * 64 + _SHORTCODE_ALPHABET.index(ch)
        except ValueError as e:
            raise ValueError(f"shortcode에 허용되지 않는 문자: {ch!r}") from e
    return n


def _fetch_post_via_iphone_api(L, instaloader, code: str):
    """doc_id 폴백 — **instaloader 자신의 iphone 경로**로 조회한다.

    직접 `requests`로 때리지 않는 이유가 셋이다(2026-09-07 라이브러리 소스 확인).

    1. **레이트 컨트롤러.** `get_iphone_json`은 `'iphone'` 전용 버킷을 거친다 —
       GraphQL의 660초 창과 달리 **1800초(30분) 슬라이딩 창**이고, 429를 맞으면
       다음 요청 시각이 30분 뒤로 밀린다. 생 requests로 우회하면 그 보호가
       사라져 계정이 잠길 수 있다.
    2. **헤더.** `ig-intended-user-id`·`x-pigeon-rawclienttime`과 이전 응답에서
       학습한 `iphone_headers`(`ig-set-*`)를 실어 보낸다. 손으로 만든 헤더는
       그 학습분을 못 싣는다.
    3. **`Post.from_iphone_struct`가 이미 있다.** 같은 응답을 진짜 `Post`로
       바꿔주므로 shim을 따로 만들 필요가 없다 — 캐러셀·영상·댓글까지 기존
       코드 경로가 그대로 돈다.

    이 경로는 로그인 세션이 있어야 한다(`_iphone_struct`도 같은 제약이다). 그래서
    익명 실패에는 쓰지 않고, 세션이 있는데 doc_id가 죽은 경우에만 구제로 쓴다.

    실패를 예외로 바꾸지 않는다 — 이미 실패한 경로의 구제 시도라, 여기서 새 예외를
    던지면 원인(doc_id 사망)이 가려진다. None을 돌려 호출부가 원래 예외를 올리게 한다.
    """
    try:
        media_id = shortcode_to_media_id(code)
        data = L.context.get_iphone_json(
            path=f"api/v1/media/{media_id}/info/", params={}
        )
        items = (data or {}).get("items") or []
        if not items:
            _log.warning("instagram: iphone 폴백 응답에 items 없음")
            return None
        _log.info("instagram: doc_id 실패 → iphone(api/v1/media/info) 폴백으로 조회 성공")
        return instaloader.Post.from_iphone_struct(L.context, items[0])
    except Exception as e:  # 폴백 실패는 원래 실패를 대체하지 않는다
        _stop_if_account_warning(e)  # R09-H2: 계정 경고만은 삼키지 않는다(세션 전용 경로)
        _log.warning("instagram: iphone 폴백 실패(%s): %s", type(e).__name__, e)
        return None


def _media_label(
    media_paths: list[str], *, has_media: bool, downloaded: bool, expected: int = 1
) -> MediaLabel:
    if not downloaded:
        return "none"
    if not has_media:
        return "none"
    if not media_paths:
        return "download_failed"
    if expected > 0 and len(media_paths) < expected:
        return "partially_downloaded"  # round-34 §C: 캐러셀 일부만 받음 — 정직 노출
    return "downloaded"


def _collect_first_instagram_comment(post) -> list[dict]:
    """post.get_comments() lazy iterator에서 첫 1개만 소비 → 변환된 댓글 list.

    round-B(.handoff/rounds/round-B-first-comment-mode-contract.md): comments=True의
    의미를 "가능한 댓글 수집"에서 "첫 댓글 1개만 수집"으로 축소한다. instaloader
    4.15.1(설치 버전) 소스 확인 결과 `Post.get_comments()`는 케이스에 따라:
    - 댓글 수가 많으면 `NodeIterator`(GraphQL pagination) 또는
      `_get_comments_via_iphone_endpoint()`를 반환 — 순회할 때마다 다음 페이지를
      추가 네트워크 요청으로 가져오는 **진짜 lazy pagination iterator**.
    - 포스트 메타데이터가 이미 전체 댓글을 포함하면(`self.comments ==
      len(comment_edges) + answers_count`) 이미 메모리에 있는 plain `list`를 반환
      (이 경우는 추가 네트워크 비용이 원래 없다).
    `itertools.islice(..., 1)`로 첫 1개만 소비하면 앞의 pagination 케이스에서
    2페이지째 이후 HTTP 요청이 발생하지 않는다 — `list(post.get_comments())[:1]`은
    iterator를 전량 소비해 이 목적을 위반하므로 사용하지 않는다(계약 §주의).

    빈 iterator(댓글 0개)에도 IndexError 없이 빈 list를 반환한다(Amendment P2 —
    "댓글 0개 엣지케이스").
    """
    return [
        {
            "id": c.id,
            "author": c.owner.username if c.owner else None,
            "text": c.text or "",
            "likes_count": getattr(c, "likes_count", 0),
            "created_at_utc": c.created_at_utc.isoformat() if c.created_at_utc else None,
        }
        for c in islice(post.get_comments(), 1)
    ]


def _resolve_instagram_comments(
    post, comments: bool, instaloader_module, *, logged_in: bool = False,
) -> tuple[list[dict], CommentsLabel, CommentCollectionMode]:
    """comments 플래그 → (collected_comments, comments_label, comment_collection_mode).

    round-B Post-Review Fix(P2, Codex 지적): `fetch()`의 `if comments: ... else:
    ...` 분기를 이 헬퍼로 뽑아낸 이유는 순수히 테스트 가능성 때문이다 — 기존
    `test_comments_false_never_calls_get_comments`는 `fetch()`를 통하지 않고
    `collected_comments = []`를 직접 손으로 구성해 `normalize()`에 넘겼기 때문에
    "comments=False면 get_comments()가 호출되지 않는다"는 실제 코드 경로를
    검증하지 못하고 있었다(normalize()가 입력을 그대로 반영한다는 것만 증명).
    이 헬퍼가 생기면 테스트는 `_resolve_instagram_comments(post, comments=False,
    ...)`를 직접 호출해 poison iterator가 실제로 안 불린다는 것을 검증할 수 있다
    (facebook `_maybe_fetch_comments()`가 이미 이 패턴으로 올바르게 테스트되고
    있었음 — round-B 최초 구현에서 IG 쪽만 이 실수를 했다).

    instaloader_module은 `fetch()`가 이미 `_build_context()`로 얻은 `instaloader`
    모듈 객체를 그대로 받는다(순환 import 없이 예외 타입에 접근하기 위함 — 이
    헬퍼 자체는 instaloader를 top-level import하지 않는다, 모듈 전체의 지연
    임포트 원칙 유지).
    """
    collected_comments: list[dict] = []
    comments_label: CommentsLabel = "not_requested"
    comment_collection_mode: CommentCollectionMode = (
        "first_only" if comments else "not_requested"
    )
    if not comments:
        return collected_comments, comments_label, comment_collection_mode

    try:
        collected_comments = _collect_first_instagram_comment(post)
        comments_label = "collected"
    except instaloader_module.exceptions.LoginRequiredException as e:
        if logged_in:
            _stop_if_account_warning(e)
        comments_label = "login_required"
    except instaloader_module.exceptions.ConnectionException as e:
        if logged_in:
            _stop_if_account_warning(e)
        comments_label = "login_required"  # 익명 차단도 사실상 로그인 요구와 동일한 결과
    except Exception as e:  # 정직 degrade — 원인 로그는 남기되 fetch 자체는 죽이지 않음
        if logged_in:
            _stop_if_account_warning(e)
        _log.warning("instagram: 댓글 수집 실패(%s): %s", type(e).__name__, e)
        comments_label = "fetch_failed"
    return collected_comments, comments_label, comment_collection_mode


def fetch(
    url: str,
    *,
    media_dir: str | Path | None = None,
    download: bool = False,
    session_file: str | Path | None = None,
    comments: bool = False,
) -> dict:
    """단일 Instagram 포스트/릴스 URL → 정규화 JSON dict.

    - session_file 미지정(기본): 익명 컨텍스트. round-09/round-10 spike 실측대로,
      IG 서버가 익명 graphql/query를 거의 항상 403으로 차단한다(docstring §로그인
      세션 필수 참조) — 이 경우 `InstagramAccessError`(access_label=
      "anonymous_blocked")로 "로그인 세션 필요"를 명확히 안내한다(빈 dict를
      성공처럼 반환하지 않음).
    - session_file 지정(opt-in): 로그인 세션으로 시도(실계정 테스트는 스코프 밖 —
      인터페이스만 제공, threads의 cookie 파일 패턴과 동일 경계).
    - comments=False(기본): get_comments()를 아예 호출하지 않는다(불필요한 IG
      요청 방지 — 익명 상태에서 추가 403 유발을 피함). meta.comment_collection_mode
      ="not_requested".
    - comments=True(round-B: "첫 댓글 1개만"): `post.get_comments()` lazy iterator에서
      `itertools.islice(..., 1)`로 첫 1개만 소비한다(2페이지째 이후 IG 네트워크
      요청 발생 안 함 — 상세: `_collect_first_instagram_comment` docstring).
      성공 시 `comments`의 길이는 0(댓글이 원래 0개) 또는 1이다. 실패 시
      comments=[]로 두고 meta.comments_label="login_required"(또는
      "fetch_failed")로 정직 degrade — 절대 조용히 빈 리스트만 반환하지 않는다
      (라벨로 원인 명시). meta.comment_collection_mode="first_only"는 성공/실패와
      무관하게 "정책상 첫 댓글만 시도했다"는 사실 자체를 표시한다(계약 §고정 meta
      필드명 — comments_label과 comment_collection_mode는 서로 다른 축).
    - download=True: media_dir(기본 "downloads")에 다운로드 — 캐러셀은 전 항목,
      단일 포스트는 미디어 1건(round-34 §C — 이전엔 캐러셀도 대표 1건만 받았다).
      CDN URL은 서명·시간제한이라 스크랩 직후 받지 않으면 만료된다(threads와 동일).

    보안 경고(trusted input): media_dir/session_file은 로컬 사용자가 지정하는 신뢰
    입력이다. 이 함수는 경로 containment를 하지 않는다(threads/youtube와 동일 경계).
    """
    code = parse_url(url)

    # 인자가 없으면 INSTAGRAM_SESSION_FILE — 익명 판정(is_anonymous)과 같은 값을 써야 한다.
    session_file = session_file or _login_path("INSTAGRAM_SESSION_FILE")
    if session_file:
        _check_account_lock()  # R09-H2: 잠금 중이면 컨텍스트도 만들지 않는다
    L, instaloader = _build_context(session_file)

    # 로그인 세션 유무에 따라 실패 시 안내 메시지·access_label을 다르게 준다
    # (round-10 §④ — "session_file 지정 또는 브라우저 프로필 쿠키 필요"를
    # 익명 실패 시에만 안내하고, 로그인 세션으로도 실패했다면 다른 원인일
    # 가능성이 높으므로 "로그인 필요" 안내를 반복하지 않는다).
    is_anonymous = session_file is None

    try:
        post = instaloader.Post.from_shortcode(L.context, code)
    except instaloader.exceptions.ConnectionException as e:
        if is_anonymous:
            raise InstagramAccessError(
                f"instagram: Instagram은 로그인 세션이 필요합니다 — 익명 접근이 IG "
                f"서버에 의해 차단됐습니다(round-09/round-10 spike에서 일관 재현, "
                f"instaloader#2682/#2678 참조). session_file 지정 또는 브라우저 "
                f"프로필 쿠키(docs/00-overview.md §9)를 사용하세요: {e}",
                access_label="anonymous_blocked",
            ) from e
        _stop_if_account_warning(e)  # R09-H2: 경고면 폴백으로 더 요청하지 않는다
        post = _fetch_post_via_iphone_api(L, instaloader, code)
        if post is None:
            raise InstagramAccessError(
                f"instagram: 포스트 조회 실패(로그인 세션 사용 중에도 접근 차단 — "
                f"세션 만료 또는 다른 IG 서버 정책 가능성, iphone 폴백도 실패): {e}",
                access_label="session_failed",
            ) from e
    except instaloader.exceptions.LoginRequiredException as e:
        if is_anonymous:
            raise InstagramAccessError(
                f"instagram: 이 포스트는 로그인이 필요합니다 — session_file 지정 또는 "
                f"브라우저 프로필 쿠키(docs/00-overview.md §9)를 사용하세요: {e}",
                access_label="anonymous_blocked",
            ) from e
        # 로그인 세션(session_file)을 이미 사용 중인데도 LoginRequiredException이면
        # "익명이라 차단"이 아니라 세션 자체의 문제(만료·권한 부족 등)다 —
        # round-10 Post-Review Fix(P2): access_label을 재사용하지 않고 구분한다.
        _stop_if_account_warning(e)  # R09-H2: 세션 중 로그인 요구는 계정 경고다
        raise InstagramAccessError(
            f"instagram: 로그인 세션 사용 중에도 로그인이 필요하다는 응답을 받았습니다 "
            f"(세션 만료 또는 이 포스트에 대한 권한 부족 가능성): {e}",
            access_label="session_failed",
        ) from e
    except TypeError as e:
        # round-09 spike로 실측: instaloader 4.15.1은 graphql/query가 403을 반환하며
        # 재시도(max_connection_attempts)를 모두 소진하면 ConnectionException을 올리지
        # 않고 내부적으로 None을 반환한 뒤 그 None을 subscript해 TypeError를 낸다
        # (instaloader GitHub #2682/#2683에 보고된 라이브러리 레벨 증상과 일치). 이
        # TypeError를 삼키지 않고 동일한 원인으로 정직하게 재포장해 올린다 — 우회
        # 시도 없음(원칙: IG 서버 정책을 코드로 뚫지 않는다).
        if is_anonymous:
            raise InstagramAccessError(
                f"instagram: Instagram은 로그인 세션이 필요합니다 — 익명 graphql/query "
                f"403이 재시도 소진 후 instaloader 내부에서 TypeError로 leak"
                f"(round-09/round-10 spike·instaloader#2682/#2683과 동일 증상, IG 서버 "
                f"측 익명 접근 차단으로 판단). session_file 지정 또는 브라우저 프로필 "
                f"쿠키(docs/00-overview.md §9)를 사용하세요: {e}",
                access_label="anonymous_blocked",
            ) from e
        # 2026-09-07: 이 leak이 죽은 doc_id에서도 나온다(세션은 멀쩡한데 응답이
        # data=null). 세션이 있으면 doc_id를 안 쓰는 api/v1 경로로 구제한 뒤,
        # 그것마저 실패할 때만 원래 실패를 올린다.
        post = _fetch_post_via_iphone_api(L, instaloader, code)
        if post is None:
            raise InstagramAccessError(
                f"instagram: 포스트 조회 실패(로그인 세션 사용 중에도 동일 TypeError leak "
                f"증상 — 죽은 doc_id 또는 세션 만료 가능성, iphone 폴백도 실패): {e}",
                access_label="session_failed",
            ) from e
    except Exception as e:
        # R09-H2: feedback_required·checkpoint·로그아웃 리다이렉트·세션 429는 instaloader가
        # AbortDownloadException(ConnectionException 아님)으로 올려 위 분기를 비켜 간다.
        if not is_anonymous:
            _stop_if_account_warning(e)
        raise

    # round-B: comment_collection_mode는 comments_label과 별개 축 — "성공/실패"가
    # 아니라 "정책상 몇 개를 시도했는가"를 표시한다(계약 §고정 meta 필드명). 이
    # 블록은 _resolve_instagram_comments()로 위임한다(round-B Post-Review Fix(P2)
    # — 헬퍼 docstring 참조: comments=False 분기가 실제로 get_comments()를
    # 호출하지 않는다는 것을 fetch() 전체를 mocking하지 않고도 단위 테스트할 수
    # 있게 하기 위함).
    collected_comments, comments_label, comment_collection_mode = (
        _resolve_instagram_comments(
            post, comments, instaloader, logged_in=not is_anonymous
        )
    )

    out_dir = str(media_dir) if media_dir else "downloads"
    media_paths: list[str] = []
    has_media = True
    if download:
        media_paths = _download_media(post, out_dir=out_dir, code=code)

    return normalize(
        post,
        source=url,
        code=code,
        comments=collected_comments,
        comments_label=comments_label,
        comment_collection_mode=comment_collection_mode,
        media_paths=media_paths,
        downloaded=download,
        has_media=has_media,
        access_label="ok",
    )


def _ext_from_url(url: str, default: str) -> str:
    path = url.split("?", 1)[0]
    m = re.search(r"\.(jpg|jpeg|png|webp|mp4|mov)$", path, re.IGNORECASE)
    return "." + m.group(1).lower() if m else default


class _SidecarEnumerationFailed(Exception):
    """캐러셀(GraphSidecar)로 확인됐으나 하위 노드 열거가 실패함(round-34 재게이트 P0)."""


def _sidecar_nodes(post) -> list:
    """캐러셀(GraphSidecar)이면 하위 노드 목록을, 캐러셀이 아니면 빈 리스트를 돌려준다.

    `typename`으로 먼저 "캐러셀인가"를 판정한다 — 이전엔 `get_sidecar_nodes()`의 모든
    예외를 삼켜 "캐러셀 아님"과 "캐러셀인데 열거 실패"를 구분하지 못했다(재게이트 실측:
    열거 실패 시 대표 1건만 받고도 `media_label="downloaded"`·`ocr_label="done"`으로
    성공을 위장 — 캐러셀 나머지가 조용히 사라짐). 진짜 열거 실패는
    `_SidecarEnumerationFailed`로 명시해 호출부가 "개수 불명"을 "0개"로 위장하지 않게 한다.
    """
    if getattr(post, "typename", None) != "GraphSidecar":
        return []
    try:
        return list(post.get_sidecar_nodes())
    except InstagramAccessError:
        raise
    except Exception as e:
        if getattr(getattr(post, "_context", None), "is_logged_in", False):
            _stop_if_account_warning(e)
        raise _SidecarEnumerationFailed(str(e)) from e


def _media_counts(post) -> tuple[int | None, int | None]:
    """(image_count, video_count) — 다운로드 전 메타 조회만으로 계산(round-34 §C).

    캐러셀은 각 sidecar 노드의 is_video로 집계, 단일 포스트는 post.is_video로 판정.
    캐러셀 열거가 실패하면 `(None, None)`을 돌려준다 — "0개"(원래 없음)로 위장하지
    않는다. `enrich_ocr`이 이 값과 실제 다운로드 수를 대조해 not_downloaded/partial을
    구분한다.
    """
    try:
        nodes = _sidecar_nodes(post)
    except _SidecarEnumerationFailed as e:
        _log.warning("instagram: 캐러셀 열거 실패(%s) — 개수 불명으로 정직 표기", e)
        return None, None
    if nodes:
        videos = sum(1 for n in nodes if bool(getattr(n, "is_video", False)))
        return len(nodes) - videos, videos
    return (0, 1) if bool(getattr(post, "is_video", False)) else (1, 0)


def _download_media(post, *, out_dir: str, code: str) -> list[str]:
    """캐러셀은 전 항목을, 단일 포스트는 대표 미디어 1건을 다운로드(round-34 §C —
    이전엔 캐러셀도 대표 1건만 받아 나머지가 ocr_label="done" 뒤에 숨는 silent-loss였다).
    항목별 실패는 그 항목만 건너뛴다 — 부분 실패도 media_label(partially_downloaded)로
    상위에서 정직 노출한다. 캐러셀 열거 자체가 실패하면(재게이트 P0) 무엇을 받아야
    할지 모르므로 다운로드를 시도하지 않고 빈 리스트를 돌려준다 — 대표 1건을 받고
    "성공"으로 위장하지 않는다. 예외를 올리지 않고 성공분만 반환.

    round-33: 다운로드는 core.media_io.download_to_file(스트리밍+상한+원자적 rename)로
    수행한다 — 재fetch 실패 시(네트워크 중단 등) 이미 받아둔 캐시 파일을 절대 훼손하지
    않는다(0바이트로 자르는 직접 open(dest,"wb")를 더 이상 쓰지 않음).
    """
    from core.media_io import download_to_file

    os.makedirs(out_dir, exist_ok=True)
    try:
        nodes = _sidecar_nodes(post)
    except _SidecarEnumerationFailed as e:
        _log.warning("instagram: 캐러셀 열거 실패(%s) — 다운로드 시도 안 함(정직 실패)", e)
        return []
    items: list[tuple[int, str | None, bool]] = []
    if nodes:
        for idx, node in enumerate(nodes, start=1):
            is_video = bool(getattr(node, "is_video", False))
            url = getattr(node, "video_url", None) if is_video else None
            url = url or getattr(node, "display_url", None) or getattr(node, "url", None)
            items.append((idx, url, is_video))
    else:
        try:
            is_video = bool(post.is_video)
            url = post.video_url if is_video else post.url
        except InstagramAccessError:
            raise
        except Exception as e:
            _log.warning("instagram: 미디어 URL 조회 실패(%s): %s", type(e).__name__, e)
            return []
        items.append((1, url, is_video))

    paths: list[str] = []
    for idx, url, is_video in items:
        if not url:
            continue
        suffix = _ext_from_url(url, ".mp4" if is_video else ".jpg")
        dest = os.path.join(out_dir, f"ig_{code}_{idx:02d}{suffix}" if nodes else f"ig_{code}{suffix}")
        ok = download_to_file(
            url, Path(dest),
            headers={"User-Agent": "Mozilla/5.0"},
            max_bytes=_MAX_MEDIA_BYTES,
        )
        if ok:
            paths.append(dest)
    return paths


def normalize(
    post,
    *,
    source: str,
    code: str,
    comments: list[dict],
    comments_label: CommentsLabel,
    comment_collection_mode: CommentCollectionMode,
    media_paths: list[str],
    downloaded: bool,
    has_media: bool,
    access_label: AccessLabel,
) -> dict:
    """instaloader Post 객체 → sipher 정규화 스키마. 공개 API.

    OCR/전사는 이 단계에서 채우지 않는다(sipher 정규화 단계에서 opt-in enrich,
    core/__init__.py fetch(ocr=, transcribe=) 참조 — threads/naver_blog와 동일).

    round-B: `comment_collection_mode`는 `comments_label`을 대체하지 않는
    별도 축이다 — "정책상 몇 개를 시도했는가"("not_requested" | "first_only")를
    표시하고, 실제 성공/실패/권한 문제는 기존 `comments_label`이 표현한다.
    """
    image_count, video_count = _media_counts(post)
    return {
        "source": source,
        "platform": "instagram",
        "body_text": post.caption or "",
        "comments": comments,
        "ocr_text": [],
        "transcript": None,
        "media_paths": media_paths,
        "meta": {
            "shortcode": code,
            "author": post.owner_username if hasattr(post, "owner_username") else None,
            "post_id": getattr(post, "mediaid", None),
            "likes": getattr(post, "likes", 0),
            "comment_count": getattr(post, "comments", 0),
            "comment_count_captured": len(comments),
            "comments_label": comments_label,
            "comment_collection_mode": comment_collection_mode,
            "is_video": bool(getattr(post, "is_video", False)),
            "image_count": image_count,   # round-34 §C: enrich_ocr 완전성 대조용 사전신호
            "video_count": video_count,
            "media_label": _media_label(
                media_paths, has_media=has_media, downloaded=downloaded,
                expected=(image_count + video_count) if image_count is not None else 0,
            ),
            "ig_access_label": access_label,
            "date_utc": post.date_utc.isoformat() if getattr(post, "date_utc", None) else None,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        },
    }
