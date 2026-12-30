#!/usr/bin/env bash
# sipher setup — LITE/FULL 프로필 venv + 의존성 설치.
# 사용법: scripts/setup.sh [lite|full] [--browsers] [--venv-dir PATH]
#   lite(기본)       : 공개 콘텐츠 + 무료 API OCR. 개인 로그인 세션 불필요.
#   full             : lite + threads/facebook/instagram/x(브라우저 로그인·쿠키 필요) + 로컬 전사 도구 권장.
#   --browsers       : playwright chromium 브라우저 바이너리까지 설치(threads/facebook).
#   --venv-dir PATH  : venv 위치 지정(미지정 시 SIPHER_HOME이 있으면 $SIPHER_HOME/.venv, 없으면 .venv).
#                      플러그인 사용자는 업데이트 후에도 유지되도록 --venv-dir "$HOME/.sipher/.venv" 권장.
#
# 설계 원칙(정직 degrade): 시스템 도구(ffmpeg/로컬 전사 도구/브라우저)가
# 없어도 setup은 막지 않는다 — 안내만 하고 종료 시 체크리스트를 출력한다.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

PROFILE="lite"
INSTALL_BROWSERS=0
VENV_DIR=""

while [[ $# -gt 0 ]]; do
  arg="$1"
  case "$arg" in
    lite|full)
      PROFILE="$arg"
      ;;
    --browsers)
      INSTALL_BROWSERS=1
      ;;
    --venv-dir)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "[에러] --venv-dir 뒤에 경로를 지정하세요." >&2
        exit 1
      fi
      VENV_DIR="$2"
      shift
      ;;
    --venv-dir=*)
      VENV_DIR="${arg#--venv-dir=}"
      if [[ -z "$VENV_DIR" ]]; then
        echo "[에러] --venv-dir= 뒤에 경로를 지정하세요." >&2
        exit 1
      fi
      ;;
    -h|--help)
      echo "사용법: $0 [lite|full] [--browsers] [--venv-dir PATH]"
      exit 0
      ;;
    *)
      echo "[에러] 알 수 없는 인자: $arg (lite|full|--browsers|--venv-dir PATH만 허용)" >&2
      exit 1
      ;;
  esac
  shift
done

if [[ "$PROFILE" != "lite" && "$PROFILE" != "full" ]]; then
  echo "[에러] profile은 lite 또는 full이어야 합니다. 받은 값: $PROFILE" >&2
  exit 1
fi

REQ_FILE="requirements-${PROFILE}.txt"
if [[ ! -f "$REQ_FILE" ]]; then
  echo "[에러] $REQ_FILE 을 찾을 수 없습니다(루트에서 실행했는지 확인하세요)." >&2
  exit 1
fi

# python 존재 확인(fail-fast)
PYTHON_BIN=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PYTHON_BIN="$candidate"
    break
  fi
done
if [[ -z "$PYTHON_BIN" ]]; then
  echo "[에러] python(3) 실행 파일을 찾을 수 없습니다. Python 3.10+ 를 설치하세요." >&2
  exit 1
fi

echo "[sipher setup] profile=$PROFILE python=$($PYTHON_BIN --version 2>&1)"

# venv 생성(이미 있으면 재사용 — 파괴 금지)
# 우선순위: --venv-dir > $SIPHER_HOME/.venv > .venv (일반 git clone 호환 유지)
if [[ -z "$VENV_DIR" ]]; then
  if [[ -n "${SIPHER_HOME:-}" ]]; then
    VENV_DIR="${SIPHER_HOME}/.venv"
  else
    VENV_DIR=".venv"
  fi
fi
if [[ -d "$VENV_DIR" ]]; then
  echo "[sipher setup] 기존 venv 재사용: $VENV_DIR"
else
  echo "[sipher setup] venv 생성: $VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

VENV_PY="$VENV_DIR/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  # Windows Git Bash venv 레이아웃 대응(Scripts/)
  VENV_PY="$VENV_DIR/Scripts/python.exe"
fi
if [[ ! -x "$VENV_PY" ]]; then
  echo "[에러] venv 안에서 python 실행 파일을 찾지 못했습니다: $VENV_DIR" >&2
  exit 1
fi

echo "[sipher setup] pip 업그레이드"
"$VENV_PY" -m pip install --upgrade pip

echo "[sipher setup] $REQ_FILE 설치"
"$VENV_PY" -m pip install -r "$REQ_FILE"

has_chrome() {
  if [[ -n "${CHROME_BIN:-}" && -x "$CHROME_BIN" ]]; then
    return 0
  fi
  for cmd in google-chrome google-chrome-stable chrome; do
    if command -v "$cmd" >/dev/null 2>&1; then
      return 0
    fi
  done
  if [[ -d "/Applications/Google Chrome.app" ]]; then
    return 0
  fi
  return 1
}

if [[ "$INSTALL_BROWSERS" -eq 1 ]]; then
  echo "[sipher setup] --browsers 지정됨 — playwright chromium 설치 시도(threads/facebook용)"
  if "$VENV_PY" -m playwright install chromium; then
    echo "[sipher setup] playwright chromium 설치 완료"
  else
    echo "[sipher setup][경고] playwright chromium 설치 실패 — 해당 기능은 나중에 필요할 때" \
         "'$VENV_PY -m playwright install chromium' 를 직접 실행하세요." >&2
  fi
elif [[ "$PROFILE" == "full" ]]; then
  if has_chrome; then
    echo "[sipher setup] 시스템 Google Chrome 발견 — Playwright Chromium 중복 설치 생략 (Threads 등에서 Chrome 채널 사용)"
  else
    echo "[sipher setup] Google Chrome 미발견 — playwright bundled chromium 설치 시도(threads/facebook용)"
    if "$VENV_PY" -m playwright install chromium; then
      echo "[sipher setup] playwright chromium 설치 완료"
    else
      echo "[sipher setup][경고] playwright chromium 설치 실패 — Chrome을 설치하거나" \
           "'$VENV_PY -m playwright install chromium' 를 직접 실행하세요." >&2
    fi
  fi
else
  echo "[sipher setup] playwright 브라우저 설치 생략(lite 기본, --browsers로 강제 가능)"
fi

echo ""
echo "======================================================================"
echo " sipher setup 완료 (profile=$PROFILE)"
echo "======================================================================"
echo "필요한 것 체크리스트 (README.ko.md / .env.example 상세):"
echo "  [ ] venv 경로       — ${VENV_DIR} (플러그인 사용자는 업데이트 유지를 위해 --venv-dir \"\$HOME/.sipher/.venv\" 권장)"
echo "  [ ] GEMINI_API_KEY  — 무료 비전 OCR(core/llm_free.py). SIPHER_HOME/.env.local(기본 ~/.sipher/.env.local)에 설정(기존 저장소 루트 .env.local 호환)."
echo "  [ ] ffmpeg          — youtube/instagram 포맷 병합·자막 변환·오디오 추출 권장(시스템 패키지)."
if [[ "$PROFILE" == "full" ]]; then
  echo "  [ ] 로컬 전사 도구  — core/transcribe.py (미설치 시 GROQ_API_KEY 무료 폴백 사용 가능)."
  echo "  [ ] 로그인 설정     — threads(deep 크롤)/facebook/x(로그인 쿠키) 및 instagram(기본 aside CLI 로그인, 미설치·미로그인 시 --collector instaloader 명시)."
fi
echo "  [ ] Google Chrome   — 일반 웹 JS 렌더에 필요. threads/facebook은 Chrome이 없으면 playwright chromium으로도 됨(--browsers로 설치)."
echo ""
echo "없는 도구는 기능이 막히지 않고 정직 라벨로 degrade됩니다(예:"
echo "conversion_label=\"skipped_no_tool\"). 자세한 내용은 README.ko.md 참조."
