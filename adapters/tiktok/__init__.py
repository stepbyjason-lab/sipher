r"""
sipher-tiktok 어댑터 — 독립 도구(패키지). pip 라이브러리(gallery-dl) 직접
subprocess 호출(벤더링 아님).

공개 API: `fetch(url) -> 정규화 JSON dict` (sipher 라우터/단독 CLI 공용).
sipher 내부를 import 하지 않는 깨끗한 경계(threads/naver_blog/instagram과 동일 원칙).

정규화 스키마: { source, platform, body_text, comments[], ocr_text[], transcript, media_paths[], meta }
설계: docs/00-overview.md. round-09 contract(.handoff/rounds/round-09-sns-adapters-contract.md).

gallery-dl은 `sys.executable -m gallery_dl`로 호출한다(PATH에 CLI 콘솔 스크립트가
없어도 동작 — adapters/youtube의 yt-dlp 호출 패턴과 동일 원칙, core/transcribe.py의
subprocess 안전 원칙도 동일: list 인자, shell=False).

이 기본 gallery-dl 경로는 댓글을 수집하지 않는다. 명시 선택하는 R52a aside 경로는
별도 모듈 `adapters.tiktok.aside`에 있다(자동 폴백 없음).
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

__all__ = ["fetch", "parse_url", "normalize"]

_log = logging.getLogger(__name__)

MediaLabel = Literal["none", "downloaded", "download_failed"]

# tiktok.com(+www.) 및 단축 링크 도메인(vt./vm.)만 허용(SSRF 방어). 단축 링크는
# gallery-dl이 자체적으로 리다이렉트를 해석하므로(round-09 spike로 확인된 바는
# 정식 tiktok.com/@user/video/<id> 경로 — vt/vm은 host 화이트리스트만 통과시키고
# video id 재구성은 하지 않는다: threads/instagram과 달리 URL 자체가 gallery-dl의
# 입력 단위이기 때문).
_HOST = re.compile(r"^(?:https?://)?(?:www\.|vt\.|vm\.)?tiktok\.com/", re.I)
# 메타 조회에서 --resolve-json을 쓰는 단축 링크. gallery-dl TiktokVmpostExtractor가 받는 주소의
# 일부이며, gallery-dl처럼 대소문자를 가린다.
_SHORT_LINK = re.compile(r"^(?:https?://)?(?:v[mt]\.tiktok\.com|(?:www\.)?tiktok\.com/t)/(?!@)[^/?#]")

_GALLERY_DL: list[str] = [sys.executable, "-m", "gallery_dl"]
_GALLERY_DL_OPTS: tuple[str, ...] = (
    "-o", "browser=firefox",
    "-o", "retry-codes=[403]",
)
_DUMP_TIMEOUT = 60
_DOWNLOAD_TIMEOUT = 180

_EMPTY_META_CAUSES = (
    ("content_restricted", "로그인이 필요하거나 공개 범위가 제한된 글일 수 있다",
     r"Login required to access this|HTTP redirect to login page"),
    ("region_locked", "지역 제한 글이다 — 다른 지역 연결(VPN/프록시)에서만 열릴 수 있다",
     r"Region locked"),
    ("not_found", "게시물이 없거나 삭제됐다",
     r"Requested \w+ not available|User account could not be found|Requested \w+ could not be found"),
    ("rate_limited", "TikTok 요청 한도에 걸렸다(HTTP 429) — 잠시 후 다시 시도할 만하다",
     r"HttpError: '429 Too Many Requests'"),
    ("blocked", "TikTok 접근이 차단됐다(HTTP 403) — 일시적 봇 차단일 수 있어 잠시 후 다시 시도할 만하다",
     r"HttpError: '403 Forbidden'"),
    ("challenge", "TikTok 봇 확인(JS 챌린지)을 넘지 못했다 — 일시적일 수 있어 다시 시도할 만하다",
     r"Failed to solve JavaScript challenge|Failed to retrieve rehydration data"),
    ("unknown", "gallery-dl이 알려진 원인을 남기지 않았다", None),
)


def _empty_meta_cause(stderr: str | None) -> tuple[str, str, str]:
    """빈 메타의 원인을 우선순위로 고르고, 해당 로그 한 줄을 근거로 남긴다."""
    text = stderr or ""
    for kind, description, pattern in _EMPTY_META_CAUSES[:-1]:
        for line in text.splitlines():
            if re.search(pattern, line):
                return kind, description, line.strip()[:200]
    kind, description, _ = _EMPTY_META_CAUSES[-1]
    return kind, description, text.strip()[-200:] or "stderr 없음"


# 본문이 "링크·정보는 댓글에서 확인하라"고 가리키는 전형적 신호. TikTok 댓글은
# 수집 미지원(R31 실측: gallery-dl·yt-dlp 미구현, comment API는 Akamai 봇차단 벽)이라,
# 이 신호가 잡히면 조용히 버리지 않고 원문에서 직접 확인하도록 정직히 안내한다.
_COMMENT_REF_RE = re.compile(r"댓글|덧글|코멘트|\bcomments?\b", re.I)


def _comment_reference_notice(desc: str, source: str) -> str | None:
    """본문이 댓글 참고를 지시하면 원문 링크를 포함한 안내 메시지, 아니면 None."""
    if desc and _COMMENT_REF_RE.search(desc):
        return ("본문이 댓글을 참고하라고 안내하지만 TikTok 댓글은 수집이 지원되지 "
                f"않습니다. 원문에서 댓글을 직접 확인하세요: {source}")
    return None


class GalleryDlError(RuntimeError):
    """gallery-dl 부재·실행 실패·출력 파싱 실패."""


def parse_url(url: str) -> str:
    """TikTok URL → 검증된(host 화이트리스트 통과) URL 그대로 반환. 실패 시 ValueError.

    threads/instagram의 parse_url과 달리 shortcode/video id를 추출해 canonical URL을
    재구성하지 않는다 — gallery-dl은 원본 URL(정식 링크든 vt/vm 단축 링크든)을 그대로
    입력 단위로 받아 자체적으로 해석하기 때문(video id 형식이 계정 유형별로 달라
    안전하게 재구성할 정규 스킴이 없음). host 화이트리스트만이 SSRF 방어선이다.
    """
    if not isinstance(url, str):
        raise ValueError("URL은 문자열이어야 합니다")
    s = url.strip()
    if len(s) > 2048:
        raise ValueError("URL이 너무 깁니다")
    if not _HOST.match(s):
        raise ValueError(f"TikTok URL이 아닙니다: {s.split('?', 1)[0]!r}")
    return s


def _run(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    cmd = _GALLERY_DL + args
    # gallery-dl(자식 python)이 stdout을 OS 로케일 코드페이지(예: 한국 Windows=cp949)로
    # 쓰면, 여기서 utf-8로 디코딩할 때 한글·이모지가 섞인 파일 경로가 깨져 `is_file()`이
    # 실패하고 미디어가 통째로 누락된다(실측 2026-07-13: PYTHONIOENCODING 미설정 환경에서
    # download_failed). 자식 stdout을 utf-8로 강제해 디코딩과 일치시킨다(환경 독립).
    # PYTHONIOENCODING만 쓴다(R32 repro: 이것만으로 9/9 복구). PYTHONUTF8은 gallery-dl.conf
    # 등 cp949 설정 로딩을 깨뜨릴 수 있어(외부 리뷰 P2) 쓰지 않는다 — stdout 수정엔 불필요.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    try:
        cp = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False, env=env,
        )
    except FileNotFoundError as e:
        raise GalleryDlError(f"파이썬 실행 파일을 찾을 수 없음: {e}") from e
    except subprocess.TimeoutExpired as e:
        raise GalleryDlError(f"gallery-dl 타임아웃({timeout}s)") from e
    return cp


def _empty_meta_error(log_text: str | None) -> GalleryDlError:
    """쓸 메타가 없을 때의 오류. 원인은 log_text에서 분류한다."""
    kind, description, evidence = _empty_meta_cause(log_text)
    return GalleryDlError(
        "gallery-dl 메타가 비어있음(비공개/삭제/차단된 URL일 수 있음)"
        f": {kind} — {description} (gallery-dl: {evidence})"
    )


def _dump_json(canonical_url: str) -> dict:
    """메타만 JSON으로 조회(다운로드 없음). 실패 시 GalleryDlError."""
    # 기본은 --dump-json. 단축 링크만 --resolve-json으로 중간 주소를 따라간다
    # (모든 주소에 쓰면 프로필 주소가 게시물 목록까지 넘어간다).
    json_flag = "--resolve-json" if _SHORT_LINK.match(canonical_url) else "--dump-json"
    # gallery-dl은 429에서 기본 60초를 기다려 _DUMP_TIMEOUT에 먼저 걸린다. 메타 조회만 바로 실패시킨다.
    cp = _run([*_GALLERY_DL_OPTS, "-o", "sleep-429=0", json_flag, "--", canonical_url],
              timeout=_DUMP_TIMEOUT)
    if cp.returncode != 0:
        tail = (cp.stderr or "").strip()[-600:]
        if "No module named" in tail and "gallery_dl" in tail:
            raise GalleryDlError("gallery-dl 미설치 — `pip install gallery-dl` 필요")
        raise GalleryDlError(f"gallery-dl 실패(rc={cp.returncode}): {tail}")
    try:
        data = json.loads(cp.stdout)
    except json.JSONDecodeError as e:
        raise GalleryDlError(f"gallery-dl 메타 JSON 파싱 실패: {e}") from e
    # gallery-dl dump-json은 [[kind, payload], ...] 형태(kind=2는 미디어 항목,
    # round-09 spike로 실측 확인). 첫 미디어 항목의 payload를 사용한다.
    if not isinstance(data, list) or not data:
        raise _empty_meta_error(cp.stderr)
    entries = [item for item in data if isinstance(item, list) and len(item) >= 2
               and isinstance(item[1], dict)]
    # kind=-1은 gallery-dl이 예외를 적은 오류 항목({error, message})이며 게시물이 아니다(rc는 0).
    errors = [item[1] for item in entries if item[0] == -1]
    payloads = [item[1] for item in entries if item[0] != -1]
    payload = next((p for p in payloads if p.get("desc") is not None), None)
    if payload is None:
        # desc 필드가 없어도(예: 슬라이드쇼 세부 payload) 첫 dict payload를 폴백으로 사용.
        payload = next(iter(payloads), None)
    if payload is None:
        if errors:
            raise _empty_meta_error("\n".join(
                [cp.stderr or "", *(f"{e.get('error')}: {e.get('message')}" for e in errors)]))
        raise GalleryDlError("gallery-dl 메타 구조가 예상과 다름(payload dict를 찾을 수 없음)")
    return payload


def _download(canonical_url: str, out_dir: str) -> list[str]:
    """실제 미디어 다운로드. 메타 JSON 조회는 다운로드하지 않으므로 별도 호출.

    다운로드된 파일 목록은 gallery-dl 표준 출력(각 줄에 저장 경로)에서 파싱한다.
    실패해도 예외를 올리지 않고 빈 리스트를 반환(media_label로 상위에서 판별).
    """
    cp = _run([*_GALLERY_DL_OPTS, "-d", out_dir, "--", canonical_url], timeout=_DOWNLOAD_TIMEOUT)
    if cp.returncode != 0:
        _log.warning("tiktok: 다운로드 실패(rc=%s): %s", cp.returncode, (cp.stderr or "")[-400:])
        return []
    # gallery-dl은 이미 존재해 재다운로드를 skip한 파일을 "# <경로>"로 출력한다(실측
    # 2026-07-13). 이 마커를 떼지 않으면 재fetch 시 캐시된 미디어가 media_paths에서
    # 통째로 누락돼(=download_failed 오판) OCR/전사가 안 돈다 — skip도 "파일 있음"이므로
    # 정상 미디어로 취급한다("주소만 넣으면 전량"이 재fetch에서도 성립하게).
    paths: list[str] = []
    for line in (cp.stdout or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("# "):
            s = s[2:].strip()
        if Path(s).is_file():
            paths.append(s)
    return paths


def fetch(url: str, *, media_dir: str | Path | None = None, download: bool = False) -> dict:
    """단일 TikTok 영상 URL → 정규화 JSON dict.

    - `python -m gallery_dl --dump-json <url>`(단축 링크만 `--resolve-json`)로 메타
      (desc/작성자/통계) 조회(항상 실행 — 다운로드 없이도 캡션·메타는 얻는다).
    - download=True면 별도로 `-d media_dir <url>`을 실행해 실제 파일을 받는다
      (메타 JSON 조회는 다운로드하지 않으므로 두 번 호출 — gallery-dl 자체 계약).
    - 첫 댓글 수집은 하지 않는다(비목표 — round-09 contract).

    보안 경고(trusted input): media_dir은 로컬 사용자가 지정하는 신뢰 입력이다.
    이 함수는 경로 containment를 하지 않는다(threads/instagram과 동일 경계).
    """
    canonical = parse_url(url)
    payload = _dump_json(canonical)

    media_paths: list[str] = []
    if download:
        out_dir = str(media_dir) if media_dir else "downloads"
        media_paths = _download(canonical, out_dir)

    return normalize(payload, source=url, media_paths=media_paths, downloaded=download)


def normalize(payload: dict, *, source: str, media_paths: list[str], downloaded: bool) -> dict:
    """gallery-dl 메타 JSON payload(단일 항목) → sipher 정규화 스키마. 공개 API.

    round-09 spike로 실측한 실제 키: desc(캡션), createTime(UNIX epoch), id,
    stats/statsV2(diggCount/commentCount/playCount/shareCount/collectCount),
    author(uniqueId/nickname/verified/...), authorStats(followerCount/...),
    video(playAddr/downloadAddr/duration/width/height/...).
    """
    stats = payload.get("stats") or {}
    author = payload.get("author") or {}
    video = payload.get("video") or {}
    # round-29 S2(smart-content-detection): content-type 사전신호 — 다운로드 없이
    # dump-json만으로 얻는다("프로브는 공짜": gallery-dl이 항상 먼저 하는 메타조회에
    # 이미 들어 있음). smart 자동라우팅(사진→OCR / 영상→전사)과 정직 라벨의 토대.
    # spike(2026-07-13 실측)로 확정: photo-mode는 post_type=="image" + imagePost.images[].
    # 정확한 이미지 수는 len(imagePost.images) — dump-json 최상위 kind=3 개수는 커버가
    # 끼어 +1이라 부정확하다.
    image_post = payload.get("imagePost") or {}
    images = image_post.get("images") or []
    image_count = len(images)
    is_photo_post = payload.get("post_type") == "image" or image_count > 0
    has_video = (not is_photo_post) and bool(video.get("playAddr") or video.get("downloadAddr"))
    # gallery-dl은 createTime을 문자열로 반환하는 경우가 관측됨(round-09 실측:
    # "1768668049", int/float 아님) — 정수/실수/숫자문자열 모두 관대하게 허용한다.
    create_time_raw = payload.get("createTime")
    created_at = None
    try:
        create_time = float(create_time_raw)
        created_at = datetime.fromtimestamp(create_time, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        created_at = None

    media_label: MediaLabel = "none"
    if downloaded:
        media_label = "downloaded" if media_paths else "download_failed"

    comment_notice = _comment_reference_notice(payload.get("desc") or "", source)

    return {
        "source": source,
        "platform": "tiktok",
        "body_text": payload.get("desc") or "",
        "comments": [],  # 첫 댓글 수집은 비목표(round-09 contract §비목표)
        "ocr_text": [],
        "transcript": None,
        "media_paths": media_paths,
        "meta": {
            "video_id": payload.get("id"),
            "author": author.get("uniqueId") or author.get("nickname"),
            "author_verified": bool(author.get("verified", False)),
            "digg_count": stats.get("diggCount", 0),
            "comment_count": stats.get("commentCount", 0),
            "play_count": stats.get("playCount", 0),
            "share_count": stats.get("shareCount", 0),
            "duration_sec": video.get("duration"),
            # round-29 S2: content-type 사전신호(다운로드 무관, 항상 존재).
            "is_photo_post": is_photo_post,
            "image_count": image_count,
            "has_video": has_video,
            # round-29 D(첫댓글 정직처리): TikTok 댓글수집은 미지원(gallery-dl dump-json이
            # 댓글을 안 채우고 yt-dlp는 /photo/를 못 씀 — R31로 분리). smart가 comments를
            # 기대해도 "조용한 빈 배열"이 아니라 '미지원'임을 정직히 노출한다.
            "comments_label": "unsupported",
            # R31: 댓글 수집은 미지원이나, 본문이 댓글 참고를 지시하면 원문 안내(정직 degrade).
            "comment_notice": comment_notice,
            "media_label": media_label,
            "created_at_utc": created_at,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        },
    }
