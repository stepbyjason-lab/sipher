"""Facebook Aside: 사용자의 Aside 브라우저에 보이는 글 하나를 읽고, 미디어는 쿠키 없이 1회 내려받는다.

`collector="aside"`를 명시했을 때만 돈다. 사람이 읽는 속도로 머문다(ASIDE_LIMITS).
잠금·간격·시간당 상한·내려받기·무손실 병합은 `adapters.instagram.aside`의 것을 그대로 쓴다.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import logging
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, unquote, urlsplit

from adapters.instagram import _ext_from_url, aside as _shared
from . import aside_mcp, normalize

_log = logging.getLogger(__name__)

# 머무는 시간과 접속 제한 — 여기 한 곳에서 바꾼다. 머무는 시간은 범위 안에서 매번 다르다.
ASIDE_LIMITS = {
    "post_dwell_seconds": (20.0, 40.0),   # 글을 연 뒤
    "photo_dwell_seconds": (6.0, 12.0),   # 사진 뷰어 한 장마다
    "min_interval_seconds": 60.0,         # 글과 글 사이
    "window_seconds": 3600,
    "max_posts_per_window": 10,
    "lock_wait_timeout_seconds": 900.0,   # 사진이 많은 앞 글은 몇 분 걸린다
}
# aside 한 번 실행은 100초에서 끊긴다. 여는 시간과 닫는 시간을 남기고 뷰어를 나눠 연다.
_RUN_BUDGET_MS = 65_000

PREFIX = "SIPHER_FACEBOOK_ASIDE:"
_CDN = _shared._CDN
_POST_PATH = re.compile(
    r"/(?:share/(?:p|r|v)/\w+|(?:reel|reels)/\d+|watch|permalink\.php|story\.php|photo(?:\.php)?"
    r"|groups/[\w.]+/(?:permalink|posts)/\w+|[\w.]+/posts/(?:[^/]+/)?\w+|[\w.]+/videos/(?:[^/]+/)?\d+)/?", re.A)
_QUERY_ID = {"watch": "v", "permalink.php": "story_fbid", "story.php": "story_fbid",
             "photo": "fbid", "photo.php": "fbid"}
_HOSTS = {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"}
_STOP_MESSAGE = "즉시 중단했습니다. 같은 계정의 확인·재시도를 멈추고 사용자에게 알리세요."
_MESSAGES = {
    "installation_missing": "aside CLI가 필요합니다. 설치하거나 collector 없이(기존 방식) 실행하세요.",
    "not_found": "글이 없거나 볼 수 없습니다.",
    "timeout": "시간 안에 페이지를 읽지 못했습니다. 다시 열지 않았습니다.",
    "execution_failed": "읽는 도중 Aside와 연결이 끊겼습니다. 다시 열지 않았습니다.",
    "redirect_rejected": "리다이렉트 또는 비허용 호스트가 거부되었습니다.",
}


class FacebookAsideError(RuntimeError):
    """고정 오류 종류. 브라우저 원문·서명 CDN 주소는 진단에 싣지 않는다."""

    def __init__(self, kind: str, *, cleanup_failed: bool = False, status_code: int | None = None,
                 retry_at: str | None = None, wait_seconds: int | None = None):
        self.kind = kind
        self.status_code = status_code
        self.retry_at = retry_at
        self.wait_seconds = wait_seconds
        if kind == "auth_required":
            message = f"로그인이 필요합니다(로그인 창 감지). {_STOP_MESSAGE}"
        elif kind in _shared._STOP:
            message = _STOP_MESSAGE
        elif kind == "download_rejected":
            message = f"CDN 내려받기가 거절되었습니다(HTTP {status_code}). 즉시 중단합니다."
        elif kind == "rate_limited":
            when = f"{retry_at} 이후" if retry_at else "잠시 후"
            message = f"Aside 보호 한도입니다. {when} 다시 시도하세요. 쿠키 방식으로 자동 전환하지 않습니다."
        else:
            message = _MESSAGES.get(kind, "수집에 실패했습니다.")
        if cleanup_failed or kind == "cleanup_failed":
            message += " 새 탭 정리를 확인하지 못했습니다. 사용자가 탭을 확인해야 합니다."
        super().__init__(f"Facebook aside [{kind}]: {message}")


@contextmanager
def _facebook_errors():
    try:
        yield
    except _shared.InstagramAsideError as exc:
        raise FacebookAsideError(
            exc.kind, cleanup_failed=exc.cleanup_failed, status_code=exc.status_code,
            retry_at=exc.retry_at, wait_seconds=exc.wait_seconds) from exc


def _parse_target(url: str) -> str:
    """단일 글·릴스·영상·사진 주소만 받아 https://www.facebook.com 주소로 돌려준다."""
    error = ValueError("Facebook 단일 글·릴스·영상·사진 HTTPS 주소 1건만 허용됩니다(프로필·타임라인 불가).")
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 33 for c in url):
        raise error
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in _HOSTS or not _POST_PATH.fullmatch(parts.path):
        raise error
    # `.`·`..`·`%2e`·`\`는 브라우저가 경로를 접어 글이 아닌 페이지를 연다.
    for segment in map(unquote, parts.path.strip("/").split("/")):
        if not segment.strip(".") or "/" in segment or "\\" in segment:
            raise error
    query = parse_qs(parts.query)
    key = _QUERY_ID.get(parts.path.strip("/"))
    if key and not re.fullmatch(r"\w+", query.get(key, [""])[0]):
        raise error
    # 글을 가리키는 값만 남긴다(추적 값은 버린다).
    kept = [f"{k}={query[k][0]}" for k in ("story_fbid", "fbid", "v", "id", "set")
            if key and k in query and re.fullmatch(r"[\w.]+", query[k][0])]
    return f"https://www.facebook.com{parts.path}" + (f"?{'&'.join(kept)}" if kept else "")


def _run(target: dict) -> dict:
    script = Path(__file__).with_name("aside_extract.js").read_text(encoding="utf-8")
    done = _shared._call(script.replace("__SIPHER_TARGET_JSON__", json.dumps(target)))
    if done.returncode and PREFIX not in (done.stdout or ""):
        # 읽는 도중 Aside와 연결이 끊겼다. 탭이 닫혔는지 알 수 없다.
        raise _shared.InstagramAsideError("execution_failed", cleanup_failed=True)
    payload = _shared._payload(done, prefix=PREFIX)
    stays = payload.get("dwell_ms")
    if isinstance(stays, list) and stays:
        label = "글" if target["mode"] == "post" else "사진"
        _say(f"{label}에 머문 시간(초): " + ", ".join(f"{ms / 1000:.1f}" for ms in stays))
    return payload


def _run_mcp(target: dict, *, stage_log: list[dict] | None = None) -> dict:
    payload = aside_mcp.fetch_reel(target, stage_log=stage_log)
    if payload.get("status") != "ok":
        raise _shared.InstagramAsideError(
            payload.get("status") or "execution_failed",
            cleanup_failed=bool(payload.get("cleanup_failed")),
        )
    stays = payload.get("dwell_ms")
    if isinstance(stays, list) and stays:
        _say("글에 머문 시간(초): " + ", ".join(f"{ms / 1000:.1f}" for ms in stays))
    if payload.get("cleanup_failed"):
        _log.warning("facebook aside: 새 탭 정리를 확인하지 못했습니다. 사용자가 탭을 확인해야 합니다.")
    return payload


def _say(message: str) -> None:
    print(f"Facebook aside: {message}", file=sys.stderr, flush=True)


def _ms(name: str) -> list[float]:
    return [seconds * 1000 for seconds in ASIDE_LIMITS[name]]


def _validate(data: dict) -> dict:
    """JS가 낸 값을 그대로 믿지 않는다 — 형식이 하나라도 어긋나면 parse_error."""
    try:
        media = data["media"]
        if not isinstance(data["body_text"], str) or not isinstance(media, list):
            raise ValueError
        declared = _shared._opt_count(data["declared_media"])
        for key in ("author", "shared_author", "shared_text", "final_url"):
            _shared._opt_str(data.get(key))
        items = []
        for item in media:
            if not isinstance(item.get("id"), str) or not item["id"].isdigit():
                raise ValueError
            # 사진 주소가 없는 것은 뷰어에서 찾는다. 영상은 주소가 없으면 못 받은 것으로 남긴다.
            missing = item.get("url") is None and item.get("dash_video_url") is None
            checked = {"kind": item["kind"]} if missing else _shared._validate_media_item(item)
            if checked["kind"] not in {"image", "video"}:
                raise ValueError
            items.append({"url": None, **checked, "id": item["id"], "page_url": _photo_page(item.get("page_url"))})
        first = data["first_comment"]
        if data["comments_state"] not in {"visible", "partial", "empty", "unavailable", "not_requested"}:
            raise ValueError
        has_reel_comments = data.get("reel_comments") is not None
        if has_reel_comments:
            raw_list = data["reel_comments"]
            raw_meta = data.get("comments_meta")
            if not isinstance(raw_list, list) or not isinstance(raw_meta, dict):
                raise ValueError
            if bool(raw_list) != (data["comments_state"] in {"visible", "partial"}):
                raise ValueError
            reel_comments = []
            for entry_c in raw_list:
                if not isinstance(entry_c, dict) or not isinstance(entry_c.get("text"), str) or not entry_c["text"]:
                    raise ValueError
                if not isinstance(entry_c.get("is_reply"), bool):
                    raise ValueError
                badges = entry_c.get("badges") or []
                if not isinstance(badges, list) or any(not isinstance(b, str) for b in badges):
                    raise ValueError
                reel_comments.append({
                    "id": _shared._opt_str(entry_c.get("id")),
                    "author": _shared._opt_str(entry_c.get("author")),
                    "text": entry_c["text"],
                    "likes": _shared._opt_count(entry_c.get("likes")),
                    "reply_count": _shared._opt_count(entry_c.get("reply_count")) or 0,
                    "is_reply": entry_c["is_reply"],
                    "parent_id": _shared._opt_str(entry_c.get("parent_id")),
                    "reply_to_author": _shared._opt_str(entry_c.get("reply_to_author")),
                    "relative_time": _shared._opt_str(entry_c.get("relative_time")),
                    "badges": badges,
                })
            for bool_key in ("panel_present", "has_more_button", "stopped_no_growth", "sort_switched"):
                if not isinstance(raw_meta.get(bool_key), bool):
                    raise ValueError
            comments_meta = {
                "panel_present": raw_meta["panel_present"],
                "panel_counter_text": _shared._opt_str(raw_meta.get("panel_counter_text")),
                "panel_shown_count": _shared._opt_count(raw_meta.get("panel_shown_count")),
                "panel_total_count": _shared._opt_count(raw_meta.get("panel_total_count")),
                "button_comment_count": _shared._opt_count(raw_meta.get("button_comment_count")),
                "has_more_button": raw_meta["has_more_button"],
                "top_level_count": _shared._opt_count(raw_meta.get("top_level_count")) or 0,
                "expanded_reply_count": _shared._opt_count(raw_meta.get("expanded_reply_count")) or 0,
                "collapsed_reply_threads": _shared._opt_count(raw_meta.get("collapsed_reply_threads")),
                "more_clicks": _shared._opt_count(raw_meta.get("more_clicks")) or 0,
                "stopped_no_growth": raw_meta["stopped_no_growth"],
                "sort_switched": raw_meta["sort_switched"],
            }
        else:
            reel_comments = None
            comments_meta = None
            if (first is not None) != (data["comments_state"] == "visible"):
                raise ValueError
        if first is not None:
            if not isinstance(first["text"], str):
                raise ValueError
            first = {"id": _shared._opt_str(first["id"]), "author": _shared._opt_str(first["author"]),
                     "text": first["text"], "likes": _shared._opt_count(first["likes"]),
                     "reply_count": _shared._opt_count(first["reply_count"]) or 0}
        hidden = data["hidden_sets"]
        for entry in hidden:
            if not _shared._opt_count(entry["count"]) or not set(entry["shown"]) <= {m["id"] for m in items} \
                    or (entry["set"] is not None and not re.fullmatch(r"pcb\.[0-9]+", entry["set"])):
                raise ValueError
        if declared != len(items) + sum(entry["count"] for entry in hidden):
            raise ValueError
        checked_out = {**data, "media": items, "first_comment": first,
                       "likes": _shared._opt_count(data["likes"]),
                       "comment_count": _shared._opt_count(data["comment_count"])}
        if has_reel_comments:
            checked_out["reel_comments"] = reel_comments
            checked_out["comments_meta"] = comments_meta
        return checked_out
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise FacebookAsideError("parse_error") from exc


def _posted_at(epoch) -> str | None:
    """게시 시각은 부가 정보라, 형식이 어긋나면 비우고 수집은 이어 간다."""
    try:
        return _shared._utc(epoch)
    except (ValueError, OverflowError, OSError):
        return None


def _photo_page(url) -> str | None:
    """뷰어로 열 사진 주소. 글 페이지가 준 facebook.com 사진 주소만 쓴다."""
    if not isinstance(url, str):
        return None
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    fbid, album = query.get("fbid", [""])[0], query.get("set", [""])[0]
    if parts.netloc.lower() not in _HOSTS or not fbid.isdigit():
        return None
    suffix = f"&set={album}" if re.fullmatch(r"[\w.]+", album) else ""
    return f"https://www.facebook.com/photo/?fbid={fbid}{suffix}"


def _album(url: str | None) -> str:
    return parse_qs(urlsplit(url or "").query).get("set", [""])[0]


def _fill_from_viewer(media: list[dict], hidden: list[dict]) -> int:
    """원본 주소가 없는 사진과 「+N」으로 숨은 사진을 뷰어에서 채운다(media를 고친다). 끝내 못 찾은 숨은 사진 수를 돌려준다.

    넘겨 보는 것은 글의 묶음(set=pcb.)뿐이다. 작성자 앨범(set=a.) 주소는 그 사진 한 장만 읽는다.
    """
    known = {m["id"]: m for m in media}
    images = [m for m in media if m["kind"] == "image"]
    missing: dict[str | None, int] = {}
    shown: dict[str, set[str]] = {}
    for entry in hidden:
        missing[entry["set"]] = missing.get(entry["set"], 0) + entry["count"]
        if entry["set"]:
            shown.setdefault(entry["set"], set()).update(entry["shown"])
    for m in images:
        name = _album(m["page_url"])
        if name.startswith("pcb."):
            shown.setdefault(name, set()).add(m["id"])
        elif m["url"] is None and m["page_url"]:
            shown[m["id"]] = {m["id"]}
    for album, inside in shown.items():
        single = not album.startswith("pcb.")
        members = [m for m in images if m["id"] in inside]
        if not members:
            continue
        first = next((m for m in members if m["url"] is None), members[-1])
        page = first["page_url"] if single else _photo_page(f"https://www.facebook.com/photo/?fbid={first['id']}&set={album}")
        visited: set[str] = set()
        while page and (missing.get(album, 0) > 0
                        or any(m["url"] is None and m["id"] not in visited for m in members)):
            need = missing.get(album, 0) + sum(1 for m in members if m["url"] is None)
            try:
                data = _run({"mode": "viewer", "url": page, "dwell_ms": _ms("photo_dwell_seconds"),
                             "budget_ms": _RUN_BUDGET_MS, "max_photos": 1 if single else need + 1})
            except _shared.InstagramAsideError as exc:
                if exc.kind not in {"timeout", "execution_failed", "data_unavailable", "not_found"}:
                    raise  # 로그인·경고·차단은 여기서 끝낸다
                _log.warning("facebook aside: 사진 뷰어를 끝까지 보지 못했습니다 — %s", FacebookAsideError(
                    exc.kind, cleanup_failed=exc.cleanup_failed))
                return sum(missing.values())
            photos = data.get("photos")
            if not isinstance(photos, list):
                raise FacebookAsideError("parse_error")
            before = len(visited)
            outside = False
            for photo in photos:
                try:
                    key, link = photo["id"], _shared._opt_cdn_url(photo["url"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise FacebookAsideError("parse_error") from exc
                if not isinstance(key, str) or not key.isdigit():
                    raise FacebookAsideError("parse_error")
                if key not in inside if single else _album(photo.get("page_url")) != album:
                    outside = True  # 글 밖(앨범 등) 사진
                    break
                if key not in inside:
                    if missing.get(album, 0) <= 0:
                        continue
                    missing[album] -= 1
                    inside.add(key)
                    if key not in known:
                        known[key] = {"kind": "video" if photo.get("video") else "image", "id": key, "url": None,
                                      "page_url": None}
                        media.append(known[key])
                        if not photo.get("video"):
                            images.append(known[key])
                            members.append(known[key])
                visited.add(key)
                known[key]["url"] = known[key]["url"] or link
            _say(f"사진 {sum(1 for m in images if m['url'])}/{len(images) + sum(missing.values())}장의 원본 주소를 찾았습니다")
            if data.get("unread"):
                _log.warning("facebook aside: 넘긴 사진 화면을 읽지 못해 뷰어를 더 열지 않습니다")
                return sum(missing.values())
            last = photos[-1] if photos else None
            if outside or len(visited) == before or not last or not last.get("has_next"):
                break
            page = _photo_page(last.get("page_url"))
    return sum(missing.values())


def _download(media: list[dict], out_dir: Path, key: str) -> tuple[list[str], list[str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    images: list[str] = []
    videos: list[str] = []
    for index, item in enumerate(media, start=1):
        source = item.get("url") or item.get("dash_video_url")
        if not source:
            continue
        video = item["kind"] == "video"
        dest = out_dir / f"fb_{key}_{index:02d}{_ext_from_url(source, '.mp4' if video else '.jpg')}"
        if video:
            if _shared._download_video(item, dest):
                videos.append(str(dest))
        elif _shared._download_one(source, dest):
            images.append(str(dest))
    return images, videos


def _body(data: dict) -> str:
    """공유한 글이면 화면처럼 원글의 작성자와 글을 이어 붙인다."""
    shared = "\n".join(filter(None, (data.get("shared_author"), data.get("shared_text")))) \
        if data.get("shared_text") else ""
    return "\n\n".join(filter(None, (data["body_text"], shared)))


def fetch(url: str, *, media_dir: str | Path | None = None, with_video: bool = True,
          comments: bool = False, limit: int | None = None) -> dict:
    """단일 Facebook 글·릴스·영상·사진 → 기존 어댑터와 같은 정규화 JSON. 재시도·자동 폴백 없음.

    media_dir가 없으면 기존 어댑터처럼 내려받지 않는다. 글이 가진 사진보다 적게 받으면
    meta.image_count(글의 사진 수)와 meta.local_image_count(받은 수)가 다르다.
    릴스에서 comments=True이면 댓글 패널을 열어 정렬 전환·'댓글 더 보기' 끝까지·접힌 답글 펼치기를
    수행하며 limit이 주어지면 그 수만큼만 수집한다.
    """
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise ValueError("limit은 1 이상의 정수여야 합니다.")
    target = _parse_target(url)
    _say("글 하나를 읽습니다(동시 1건·글 사이 간격·시간당 상한 자동 적용). 로그인·경고·차단 화면이 보이면 "
         "즉시 멈추고 보고하세요(같은 글 자동 반복 열기 금지).")
    with _facebook_errors():
        with _shared._acquire_aside_slot(ASIDE_LIMITS, name="facebook-aside"):
            run_req = {
                "mode": "post", "url": target, "comments": bool(comments),
                "dwell_ms": _ms("post_dwell_seconds"), "budget_ms": 76_000,
            }
            if limit is not None:
                run_req["limit"] = limit
            raw = _run_mcp(run_req) if comments and aside_mcp.is_reel_target(target) else _run(run_req)
            data = _validate(raw)
            media = data["media"]
            missing = _fill_from_viewer(media, data["hidden_sets"])
        wanted = [m for m in media if with_video or m["kind"] == "image"]
        key = re.sub(r"\W", "", media[0]["id"]) if media else ""
        images, videos = _download(wanted, Path(media_dir), key) if media_dir and wanted else ([], [])

    photos = [m for m in media if m["kind"] == "image"]
    clips = [m for m in media if m["kind"] == "video"]
    # 글이 가진 수를 그대로 센다: 주소를 못 얻은 사진도 자리를 차지한다.
    photo_total = len(photos) + missing
    if len(images) < photo_total and media_dir:
        _log.warning("facebook aside: 사진 %d장 중 %d장만 받았습니다", photo_total, len(images))
    first = data["first_comment"]
    post = {
        "permalink": url,
        "text": _body(data),
        "image_urls": [m["url"] for m in photos] + [None] * (photo_total - len(photos)),
        "local_images": images,
        # 라벨 값은 기존 어댑터의 것이다: 원본 크기만 받으므로 fullsize_viewer, 페이지가 받아 온 영상 주소라 network_capture.
        "fullsize_label": "fullsize_viewer" if any(m["url"] for m in photos) else "none",
        "video_urls": [m.get("url") or m.get("dash_video_url") for m in clips],
        "local_videos": videos,
        "video_label": "network_capture" if any(m.get("url") or m.get("dash_video_url") for m in clips) else "none",
        "final_url": data.get("final_url"),
        "post_video_count": len(clips),
        "likes": data["likes"],
        "comments": data["comment_count"],
    }
    if comments:
        if data.get("reel_comments") is not None:
            reel_cmts = data["reel_comments"]
            cmeta = data["comments_meta"]
            post["comments_raw"] = reel_cmts
            post["comments_label"] = {
                "visible": "collected", "partial": "partial", "empty": "none"
            }.get(data["comments_state"], "fetch_failed")
            post["comment_collection_mode"] = "reel_panel"
            post["comments_meta"] = cmeta
            _say(
                f"릴스 댓글 {len(reel_cmts)}개 수집"
                f"(최상위 {cmeta['top_level_count']}·답글 {cmeta['expanded_reply_count']}, "
                f"패널 표기 {cmeta['panel_total_count'] if cmeta['panel_total_count'] is not None else '없음'})"
            )
        else:
            post["comments_raw"] = [first] if first else []
            post["comments_label"] = {"visible": "collected", "empty": "none"}.get(data["comments_state"], "fetch_failed")
    result = normalize(post, source=url)
    result["meta"].update(collector="aside", author=data.get("author"),
                          date_utc=_posted_at(data.get("taken_at")))
    return result
