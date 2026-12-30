r"""sipher 공유 설정·인증·잠금 경로 단일 정본(`SIPHER_HOME`, 기본 `~/.sipher`).

규칙:
- `SIPHER_HOME` 환경변수가 비어 있지 않게 설정되면 엄격히 그 디렉터리 아래의
  `.env.local`과 `.sipher-auth/`만 사용한다(격리 시험·다중 환경 분리 보장).
- `SIPHER_HOME` 미설정 시:
  - 기본 홈은 `~/.sipher`.
  - `.env.local`: 현재 sipher 루트(저장소/플러그인 루트)에 `.env.local`이 있으면
    기존 사용자 호환을 위해 그대로 쓰고, 없으면 `~/.sipher/.env.local`을 쓴다.
  - `.sipher-auth/`(동시 실행 잠금·상태 파일·새 계정 경고 잠금): 항상
    `~/.sipher/.sipher-auth/`를 써서 서로 다른 플러그인 버전 폴더가 같은 잠금을 공유한다.
  - 기존 `instagram-account-warning.lock` 검사는 홈과 현재 sipher 루트 양쪽을 모두
    확인해 어느 한쪽이라도 있으면 세션 요청을 차단한다.
- 순수 표준 라이브러리(`os`, `pathlib`)만 사용해 어댑터·코어 어디서나 지연 없이 import한다.
"""
from __future__ import annotations

import os
from pathlib import Path

__all__ = [
    "env_sipher_home",
    "sipher_home",
    "repo_root",
    "env_file",
    "auth_dir",
    "account_warning_lock_path",
    "account_warning_lock_candidates",
    "load_env_file",
    "read_env_value",
    "login_path",
]

ACCOUNT_WARNING_LOCK_NAME = "instagram-account-warning.lock"
_DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def env_sipher_home() -> Path | None:
    """`SIPHER_HOME`이 비어 있지 않게 설정됐으면 해석된 Path, 아니면 None."""
    raw = os.environ.get("SIPHER_HOME", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def sipher_home() -> Path:
    """공유 홈 디렉터리 — `SIPHER_HOME` 우선, 미설정 시 `~/.sipher`."""
    return env_sipher_home() or (Path.home() / ".sipher")


def repo_root() -> Path:
    """현재 실행 중인 sipher 패키지(저장소 또는 플러그인) 루트."""
    return _DEFAULT_ROOT


def env_file(root: Path | None = None, *, force_root: bool = False) -> Path:
    """읽기·쓰기에 사용할 단일 `.env.local` 경로."""
    if force_root:
        repo = root if root is not None else repo_root()
        return repo / ".env.local"
    explicit = env_sipher_home()
    if explicit is not None:
        return explicit / ".env.local"
    repo = root if root is not None else repo_root()
    repo_env = repo / ".env.local"
    if repo_env.exists():
        return repo_env
    return sipher_home() / ".env.local"


def auth_dir() -> Path:
    """공유 인증·잠금 디렉터리(`.sipher-auth/`)."""
    return sipher_home() / ".sipher-auth"


def account_warning_lock_path() -> Path:
    """새 Instagram 계정 경고 잠금을 기록할 경로(판이 올라가도 유지되는 홈 자리)."""
    return auth_dir() / ACCOUNT_WARNING_LOCK_NAME


def account_warning_lock_candidates(root: Path | None = None, *, force_root: bool = False) -> tuple[Path, ...]:
    """검사할 Instagram 계정 경고 잠금 경로 목록.

    - `SIPHER_HOME` 명시 시: 엄격히 그 안의 잠금 파일 하나만 검사.
    - 미설정 시: 홈(`~/.sipher/.sipher-auth/...`)과 현재 sipher 루트 양쪽을 모두 검사.
    """
    if force_root:
        repo = root if root is not None else repo_root()
        return (repo / ".sipher-auth" / ACCOUNT_WARNING_LOCK_NAME,)
    home_lock = account_warning_lock_path()
    if env_sipher_home() is not None:
        return (home_lock,)
    repo = root if root is not None else repo_root()
    repo_lock = repo / ".sipher-auth" / ACCOUNT_WARNING_LOCK_NAME
    if repo_lock.resolve(strict=False) == home_lock.resolve(strict=False):
        return (home_lock,)
    return (home_lock, repo_lock)


def load_env_file(path: Path) -> dict[str, str]:
    """`.env.local` 형식(`KEY=VALUE`, `#` 주석, UTF-8 BOM 허용)을 dict로 읽는다."""
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value:
            env[key] = value
    return env


def read_env_value(key: str, root: Path | None = None, *, force_root: bool = False) -> str | None:
    """`env_file()`에서 `key` 값만 읽는다(마지막 선언 우선, 빈 값은 None)."""
    path = env_file(root, force_root=force_root)
    if not path.is_file():
        return None
    value: str | None = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, raw = line.strip().partition("=")
        if sep and name.strip() == key:
            value = raw.strip().strip('"').strip("'") or None
    return value


def login_path(key: str, root: Path | None = None, *, force_root: bool = False) -> Path | None:
    """로그인 파일 경로: `env_file()`의 `key` → 같은 이름의 환경변수 순.

    상대경로 해석:
    - `force_root=True`(테스트 격리용)면 `root` 기준.
    - `env_file()`이 존재하면 그 부모 디렉터리 기준.
    - 없으면 `SIPHER_HOME` 명시 시 `sipher_home()` 기준.
    - 미설정 시 `repo_root`에 해당 상대경로가 이미 있으면 `repo_root`(기존 호환),
      없으면 `sipher_home()` 기준.
    """
    ef = env_file(root, force_root=force_root)
    value = read_env_value(key, root, force_root=force_root) or os.environ.get(key)
    if not value:
        return None
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    if force_root:
        repo = root if root is not None else repo_root()
        return repo / path
    if ef.is_file():
        return ef.parent / path
    if env_sipher_home() is not None:
        return sipher_home() / path
    repo = root if root is not None else repo_root()
    repo_candidate = repo / path
    if repo_candidate.exists():
        return repo_candidate
    return sipher_home() / path
