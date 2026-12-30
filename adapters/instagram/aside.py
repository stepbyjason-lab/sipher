"""Instagram Aside: 게시물·릴스 본문/댓글 수집 및 서명 CDN 1회 쿠키 없는 원본 내려받기."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import json
import logging
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from core import paths as _paths
from adapters.tiktok import aside as _shared
from . import _MAX_MEDIA_BYTES, _ext_from_url, _media_label

_log = logging.getLogger(__name__)
_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
_ROOT = _DEFAULT_ROOT

# Aside 과부하·대량 수집 방지 기본 제한 (호출자 무관하게 어댑터 자체에서 강제, 한 곳에서 조정)
# lock_wait_timeout_seconds(130s) >= min_interval_seconds(15s) + _shared.TIMEOUT(100s) + 여유(15s)
ASIDE_LIMITS = {
    "min_interval_seconds": 15.0,        # 게시물 사이 최소 간격(초)
    "window_seconds": 3600,              # 이동 시간 창(1시간)
    "max_posts_per_window": 10,          # 창 내 최대 처리 게시물 수(일상 노트 수 건 허용, 수십 건 몰아치기 차단)
    "lock_wait_timeout_seconds": 130.0,  # 다른 프로세스 완료 대기 상한(초)
}

PREFIX = "SIPHER_INSTAGRAM_ASIDE:"
MAX_MEDIA = 20  # Instagram carousel 상한(현재 20장)
MAX_URL_LENGTH = 2048
MAX_MEDIA_URL_LENGTH = 4096
_CDN = re.compile(r"^https://(?:[a-z0-9-]+\.)*(?:cdninstagram\.com|fbcdn\.net)/", re.I)
_POST_URL_RE = re.compile(r"/(p|reel|reels)/([A-Za-z0-9_-]+)/?")
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_STOP = {"auth_required", "account_warning", "captcha", "access_restricted"}
_ERRORS = _STOP | {
    "not_found",
    "data_unavailable",
    "parse_error",
    "redirect_rejected",
    "cleanup_failed",
    "download_rejected",
    "rate_limited",
    "timeout",
}


class InstagramAsideError(RuntimeError):
    """고정 오류 종류. 브라우저 원문·서명 CDN URL·토큰은 진단에 싣지 않는다."""

    def __init__(
        self,
        kind: str,
        *,
        cleanup_failed: bool = False,
        status_code: int | None = None,
        retry_at: str | None = None,
        wait_seconds: int | None = None,
    ):
        self.kind = kind
        self.cleanup_failed = cleanup_failed
        self.status_code = status_code
        self.retry_at = retry_at
        self.wait_seconds = wait_seconds
        if kind == "installation_missing":
            message = "aside CLI가 필요합니다. 설치하거나 collector='instaloader'를 명시하세요."
        elif kind in _STOP:
            message = "즉시 중단했습니다. 같은 계정의 확인·재시도를 멈추고 사용자에게 알리세요."
        elif kind == "download_rejected":
            if status_code is not None:
                message = f"CDN 내려받기가 거절되었습니다(HTTP {status_code}). 즉시 중단합니다."
            else:
                message = "CDN 내려받기가 거절되었습니다. 즉시 중단합니다."
        elif kind == "redirect_rejected":
            message = "리다이렉트 또는 비허용 호스트가 거부되었습니다."
        elif kind == "rate_limited":
            if retry_at and wait_seconds is not None:
                mins, secs = divmod(max(1, wait_seconds), 60)
                wait_txt = f"{mins}분 {secs}초" if mins else f"{secs}초"
                message = (
                    f"Aside 단기 보호 한도 도달: 약 {wait_txt} 뒤({retry_at} 이후) 다시 시도할 수 있습니다. "
                    "대기열이나 instaloader(쿠키) 자동 전환은 하지 않습니다."
                )
            else:
                message = (
                    "Aside 보호 잠금 대기 시간을 초과했습니다. 잠시 후 다시 시도하세요. "
                    "대기열이나 instaloader(쿠키) 자동 전환은 하지 않습니다."
                )
        else:
            message = "수집에 실패했습니다."
        if cleanup_failed or kind == "cleanup_failed":
            message += " 새 탭 정리를 확인하지 못했습니다. 사용자가 탭을 확인해야 합니다."
        super().__init__(f"Instagram aside [{kind}]: {message}")


def _guard_dir() -> Path:
    if _ROOT != _DEFAULT_ROOT:
        return _ROOT / ".sipher-auth"
    return _paths.auth_dir()


def _valid_timestamp(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    ts = float(value)
    if not math.isfinite(ts) or ts <= 0:
        return None
    return ts


def _load_state(state_path: Path) -> tuple[list[float], float | None]:
    if not state_path.exists():
        return [], None
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return [], None
    if not isinstance(raw, dict):
        return [], None
    raw_list = raw.get("timestamps")
    timestamps: list[float] = []
    if isinstance(raw_list, list):
        for item in raw_list:
            ts = _valid_timestamp(item)
            if ts is not None:
                timestamps.append(ts)
    last_at = _valid_timestamp(raw.get("last_at"))
    if last_at is None and timestamps:
        last_at = max(timestamps)
    return timestamps, last_at


def _save_state(state_path: Path, timestamps: list[float], last_at: float | None) -> None:
    payload = json.dumps({"timestamps": timestamps, "last_at": last_at})
    fd, tmp_name = tempfile.mkstemp(
        dir=str(state_path.parent),
        prefix=f".{state_path.stem}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        for attempt in range(5):
            try:
                os.replace(tmp_path, state_path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


@contextmanager
def _file_lock(lock_path: Path, *, timeout: float):
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOINHERIT", 0)
    fd = os.open(str(lock_path), flags, 0o600)
    locked = False
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError as exc:
                retryable = isinstance(exc, (PermissionError, BlockingIOError)) or exc.errno in (
                    errno.EACCES,
                    errno.EAGAIN,
                    errno.EDEADLOCK,
                )
                if not retryable:
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise InstagramAsideError("rate_limited") from exc
                time.sleep(min(0.05, remaining))
        yield
    finally:
        try:
            if locked:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)


@contextmanager
def _acquire_aside_slot(limits: dict | None = None, *, name: str = "instagram-aside"):
    limits = limits or ASIDE_LIMITS
    min_interval = float(limits["min_interval_seconds"])
    window_seconds = float(limits["window_seconds"])
    max_posts = int(limits["max_posts_per_window"])
    lock_timeout = float(limits["lock_wait_timeout_seconds"])

    guard_dir = _guard_dir()
    guard_dir.mkdir(parents=True, exist_ok=True)
    lock_path = guard_dir / f"{name}.lock"
    state_path = guard_dir / f"{name}-state.json"

    with _file_lock(lock_path, timeout=lock_timeout):
        now = time.time()
        timestamps, last_at = _load_state(state_path)
        active = sorted(ts for ts in timestamps if now - window_seconds < ts <= now + 300.0)

        if len(active) >= max_posts:
            oldest = active[0]
            retry_epoch = oldest + window_seconds
            wait_secs = max(1, math.ceil(retry_epoch - now))
            retry_at = datetime.fromtimestamp(retry_epoch).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
            raise InstagramAsideError("rate_limited", retry_at=retry_at, wait_seconds=wait_secs)

        if last_at is not None and min_interval > 0:
            wait = max(0.0, min(min_interval, last_at + min_interval - now))
            if wait > 0:
                mono_cap = time.monotonic() + wait + 0.1
                target_wall = now + wait
                while True:
                    rem = target_wall - time.time()
                    if rem <= 0 or time.monotonic() >= mono_cap:
                        break
                    time.sleep(rem)

        t_start = time.time()
        active = sorted(ts for ts in active if t_start - window_seconds < ts <= t_start + 300.0)
        active.append(t_start)
        _save_state(state_path, active, t_start)

        try:
            yield
        finally:
            t_end = max(t_start, time.time())
            _save_state(state_path, active, t_end)


def _call(script: str):
    """TikTok aside의 실행부(설치 확인·repl 호출·시간 상한)를 그대로 쓴다."""
    try:
        return _shared._run(_shared._executable(), script)
    except _shared.AsideError as exc:
        raise InstagramAsideError(exc.kind, cleanup_failed=(exc.kind == "timeout")) from exc


def _payload(cp, *, prefix: str = PREFIX) -> dict:
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate key")
            value[key] = item
        return value

    try:
        run = json.loads(cp.stdout, object_pairs_hook=unique)["run"]
        if not isinstance(run, dict):
            raise ValueError
        texts = [c["text"] for c in run["content"] if c.get("type") == "text"]
        lines = [ln for t in texts for ln in t.splitlines() if ln.startswith(prefix)]
        if len(lines) != 1:
            raise ValueError
        payload = json.loads(lines[0][len(prefix):], object_pairs_hook=unique)
        kind = payload.get("status") if isinstance(payload, dict) else None
        if not isinstance(kind, str) or kind not in _ERRORS | {"ok"}:
            raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise InstagramAsideError("parse_error") from exc
    cleanup = payload.get("cleanup_failed") is True
    if kind in _STOP:  # 경고는 종료코드·브라우저 오류보다 먼저 알린다
        raise InstagramAsideError(kind, cleanup_failed=cleanup)
    if run.get("error"):
        raise InstagramAsideError("browser_unavailable", cleanup_failed=cleanup)
    if cp.returncode:
        raise InstagramAsideError("execution_failed", cleanup_failed=cleanup)
    if kind != "ok":
        raise InstagramAsideError(kind, cleanup_failed=cleanup)
    if cleanup:
        raise InstagramAsideError("cleanup_failed")
    return payload


def _opt_str(value) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError
    return value


def _opt_cdn_url(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > MAX_MEDIA_URL_LENGTH:
        raise ValueError
    if not _CDN.match(value):
        raise ValueError
    return value


def _utc(epoch) -> str | None:
    if epoch is None:
        return None
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch <= 0:
        raise ValueError
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _opt_count(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError
    return value


def _validate_media_item(item) -> dict:
    if not isinstance(item, dict):
        raise ValueError
    kind = item.get("kind")
    if kind == "image":
        url = _opt_cdn_url(item.get("url"))
        if url is None:
            raise ValueError
        return {"kind": "image", "url": url}
    if kind == "video":
        prog = _opt_cdn_url(item.get("url"))
        dash_video = _opt_cdn_url(item.get("dash_video_url"))
        dash_audio = _opt_cdn_url(item.get("dash_audio_url"))
        has_audio = item.get("has_audio")
        if has_audio is not None and not isinstance(has_audio, bool):
            raise ValueError
        if prog is None and dash_video is None:
            raise ValueError
        return {
            "kind": "video",
            "url": prog,
            "dash_video_url": dash_video,
            "dash_audio_url": dash_audio,
            "has_audio": has_audio,
        }
    raise ValueError


def _validate(data: dict, code: str) -> dict:
    """JS가 낸 값을 그대로 믿지 않는다 — 형식이 하나라도 어긋나면 parse_error."""
    try:
        if data["shortcode"] != code:
            raise ValueError
        body = data["body_text"]
        raw_media = data["media"]
        media_type = data["media_type"]
        if not isinstance(body, str) or not isinstance(raw_media, list) or len(raw_media) > MAX_MEDIA:
            raise ValueError
        if media_type not in {"photo", "video", "carousel", "unknown"}:
            raise ValueError
        if media_type == "unknown" and raw_media:
            raise ValueError
        if media_type != "unknown" and not raw_media:
            raise ValueError

        media = [_validate_media_item(item) for item in raw_media]
        single = {"photo": "image", "video": "video"}.get(media_type)
        if single and (len(media) != 1 or media[0]["kind"] != single):
            raise ValueError

        if data["comments_state"] not in {"visible", "empty", "unavailable"}:
            raise ValueError
        first = data["first_comment"]
        if (first is not None) != (data["comments_state"] == "visible"):
            raise ValueError
        if first is not None:
            if not isinstance(first, dict) or not isinstance(first.get("text"), str) or not first["text"].strip():
                raise ValueError
            first = {
                "id": _opt_str(first.get("id")),
                "author": _opt_str(first.get("author")),
                "text": first["text"],
                "likes_count": _opt_count(first.get("likes_count")),
                "created_at_utc": _utc(first.get("created_at")),
            }
        return {
            **data,
            "media": media,
            "author": _opt_str(data.get("author")),
            "post_id": _opt_str(data.get("post_id")),
            "date_utc": _utc(data.get("taken_at")),
            "like_count": _opt_count(data.get("like_count")),
            "comment_count": _opt_count(data.get("comment_count")),
            "first_comment": first,
        }
    except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
        raise InstagramAsideError("parse_error") from exc


_TARGET_URL_ERR = (
    "Instagram 단일 게시물(/p/)·릴스(/reel/, /reels/) HTTPS URL 1건만 허용됩니다"
    "(계정 프로필·다중 URL 일괄 수집 불가)."
)


def _parse_target(url: str) -> tuple[str, str]:
    """허용된 /p/, /reel/, /reels/ HTTPS URL에서 경로 종류와 shortcode만 꺼낸다."""
    if not isinstance(url, str) or len(url) > MAX_URL_LENGTH:
        raise ValueError(_TARGET_URL_ERR)
    if any(ord(ch) < 32 or ch.isspace() for ch in url):
        raise ValueError(_TARGET_URL_ERR)
    parts = urlsplit(url)
    match = _POST_URL_RE.fullmatch(parts.path)
    if parts.scheme != "https" or parts.netloc.lower() not in {"instagram.com", "www.instagram.com"} or not match or parts.fragment:
        raise ValueError(_TARGET_URL_ERR)
    return match.group(1), match.group(2)


def _temp_track_path(dest: Path, tag: str) -> Path:
    fd, name = tempfile.mkstemp(dir=str(dest.parent), prefix=f".{dest.stem}.{tag}.", suffix=".mp4")
    os.close(fd)
    return Path(name)


def _download_one(url: str, dest: Path) -> bool:
    """쿠키 없는 1회 CDN 내려받기. HTTP 거절·리다이렉트 거부는 재시도 없이 즉시 예외."""
    from core.media_io import download_to_file_result

    res = download_to_file_result(
        url,
        dest,
        headers=_HEADERS,
        max_bytes=_MAX_MEDIA_BYTES,
        host_pattern=_CDN,
        require_https=True,
    )
    if res.ok:
        return True
    if res.reason in {"host_rejected", "redirect_rejected"}:
        raise InstagramAsideError("redirect_rejected")
    if res.reason == "http_error":
        raise InstagramAsideError("download_rejected", status_code=res.status_code)
    _log.warning("aside: 미디어 내려받기 실패(%s): %s", res.reason, dest.name)
    return False


def _mux_dash_av(video_path: Path, audio_path: Path, out_mux: Path) -> bool:
    """무손실 stream copy(-c copy)로 분리된 DASH 비디오·오디오를 MP4로 합친다."""
    from core.transcribe import _ffmpeg_path, probe_audio

    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        _log.warning("aside: ffmpeg가 없어 DASH 무손실 병합을 완료할 수 없습니다")
        return False
    args = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(out_mux),
    ]
    try:
        cp = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            shell=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        _log.warning("aside: ffmpeg 무손실 병합 실패(%s)", type(exc).__name__)
        return False
    if cp.returncode != 0 or not out_mux.is_file():
        _log.warning("aside: ffmpeg 무손실 병합 비정상 종료(rc=%s)", cp.returncode)
        return False
    if probe_audio(out_mux) is not True:
        _log.warning("aside: 병합 결과 오디오 스트림 검증 실패(%s)", out_mux.name)
        return False
    return True


def _download_video(item: dict, dest: Path) -> bool:
    """progressive 우선 1회 내려받기 → 무음이면 DASH 오디오 1회 추가 후 무손실 병합."""
    from core.transcribe import probe_audio

    prog_url = item.get("url")
    dash_video_url = item.get("dash_video_url")
    dash_audio_url = item.get("dash_audio_url")
    has_audio = item.get("has_audio")
    primary_url = prog_url or dash_video_url
    if not primary_url:
        return False

    tmp_vid: Path | None = None
    tmp_aud: Path | None = None
    tmp_mux: Path | None = None
    try:
        tmp_vid = _temp_track_path(dest, "vid")
        if not _download_one(primary_url, tmp_vid):
            return False

        audio_present = probe_audio(tmp_vid)
        if audio_present is True or has_audio is False:
            tmp_vid.replace(dest)
            tmp_vid = None
            return True

        need_mux = bool(dash_audio_url) and (audio_present is False or prog_url is None)
        if not need_mux:
            if prog_url is None and has_audio is True:
                _log.warning("aside: DASH 오디오 트랙이 없어 영상 병합을 중단합니다")
                return False
            tmp_vid.replace(dest)
            tmp_vid = None
            return True

        tmp_aud = _temp_track_path(dest, "aud")
        if not _download_one(dash_audio_url, tmp_aud):
            return False

        tmp_mux = _temp_track_path(dest, "mux")
        if not _mux_dash_av(tmp_vid, tmp_aud, tmp_mux):
            return False
        tmp_mux.replace(dest)
        tmp_mux = None
        return True
    finally:
        for leftover in (tmp_vid, tmp_aud, tmp_mux):
            if leftover is not None:
                try:
                    leftover.unlink(missing_ok=True)
                except OSError as exc:
                    _log.debug("임시 트랙 정리 실패 %s — %s", leftover.name, type(exc).__name__)


def _download(media: list[dict], *, out_dir: str | Path, code: str) -> list[str]:
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for idx, item in enumerate(media, start=1):
        stem = f"ig_{code}_{idx:02d}" if len(media) > 1 else f"ig_{code}"
        if item["kind"] == "video":
            src_for_ext = item.get("url") or item.get("dash_video_url") or ""
            dest = out_path / (stem + _ext_from_url(src_for_ext, ".mp4"))
            if _download_video(item, dest):
                paths.append(str(dest))
        else:
            dest = out_path / (stem + _ext_from_url(item["url"], ".jpg"))
            if _download_one(item["url"], dest):
                paths.append(str(dest))
    return paths


def fetch(
    url: str,
    *,
    media_dir: str | Path | None = None,
    download: bool = False,
    comments: bool = False,
    session_file: str | Path | None = None,
) -> dict:
    """단일 Instagram 게시물·릴스 → 정규화 JSON. 탭 1개, 재시도 없음."""
    kind, code = _parse_target(url)
    if session_file is not None:
        raise ValueError("session_file은 collector='instaloader'에서만 씁니다")
    target_url = f"https://www.instagram.com/{kind}/{code}/"
    script = Path(__file__).with_name("aside_extract.js").read_text(encoding="utf-8")
    script = script.replace(
        "__SIPHER_TARGET_JSON__",
        json.dumps({"url": target_url, "shortcode": code, "comments": bool(comments)}),
    )
    print(
        "Instagram aside: 한 번에 탭 1개를 열어 읽습니다(동시 1건·최소 간격·시간당 상한 자동 적용). "
        "접속 사이 충분한 간격을 유지하고, 계정 경고·로그인 벽·차단이 한 번이라도 보이면 "
        "즉시 멈추고 보고하세요(같은 글 자동 반복 열기 금지).",
        file=sys.stderr,
        flush=True,
    )
    with _acquire_aside_slot():
        cp = _call(script)
    data = _validate(_payload(cp), code)

    media = data["media"]
    videos = sum(1 for m in media if m["kind"] == "video")
    paths = _download(media, out_dir=media_dir or "downloads", code=code) if (download and media) else []
    first = data["first_comment"]
    if not comments:
        collected, label, mode = [], "not_requested", "not_requested"
    elif data["comments_state"] == "unavailable":
        collected, label, mode = [], "fetch_failed", "first_only"
    else:
        collected, label, mode = ([first] if first else []), "collected", "first_only"
    return {
        "source": url,
        "platform": "instagram",
        "body_text": data["body_text"],
        "comments": collected,
        "ocr_text": [],
        "transcript": None,
        "media_paths": paths,
        "meta": {
            "collector": "aside",
            "shortcode": code,
            "author": data["author"],
            "post_id": data["post_id"],
            "likes": data["like_count"],
            "comment_count": data["comment_count"],
            "comment_count_captured": len(collected),
            "comments_label": label,
            "comment_collection_mode": mode,
            "is_video": None if data["media_type"] == "unknown" else data["media_type"] == "video",
            "image_count": None if data["media_type"] == "unknown" else len(media) - videos,
            "video_count": None if data["media_type"] == "unknown" else videos,
            "media_label": _media_label(paths, has_media=True, downloaded=download, expected=len(media)),
            "ig_access_label": "ok",
            "date_utc": data["date_utc"],
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        },
    }
