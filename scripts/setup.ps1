# sipher setup — LITE/FULL 프로필 venv + 의존성 설치 (PowerShell)
# 사용법: scripts/setup.ps1 [-Profile lite|full] [-Browsers] [-VenvDir PATH]
#   -Profile lite(기본): 공개 콘텐츠 + 무료 API OCR. 개인 로그인 세션 불필요.
#   -Profile full      : lite + threads/facebook/instagram/x(브라우저 로그인·쿠키 필요) + 로컬 전사 도구 권장.
#   -Browsers          : playwright chromium 브라우저 바이너리까지 설치.
#   -VenvDir PATH      : venv 위치 지정(미지정 시 SIPHER_HOME 환경변수가 있으면 $SIPHER_HOME\.venv, 없으면 .venv).
#                        플러그인 사용자는 판이 올라가도 유지되도록 -VenvDir "$HOME\.sipher\.venv" 권장.
#
# 설계 원칙(정직 degrade): 시스템 도구(ffmpeg/로컬 전사 도구/브라우저)가
# 없어도 setup은 막지 않는다 — 안내만 하고 종료 시 체크리스트를 출력한다.

param(
    [ValidateSet("lite", "full")]
    [string]$Profile = "lite",
    [switch]$Browsers,
    [string]$VenvDir = ""
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Split-Path -Parent $ScriptDir
Set-Location $RootDir

$ReqFile = "requirements-$Profile.txt"
if (-not (Test-Path $ReqFile)) {
    Write-Error "[에러] $ReqFile 을 찾을 수 없습니다(루트에서 실행했는지 확인하세요)."
    exit 1
}

# python 존재 확인(fail-fast)
$PythonBin = $null
foreach ($candidate in @("python", "python3", "py")) {
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($cmd) {
        $PythonBin = $candidate
        break
    }
}
if (-not $PythonBin) {
    Write-Error "[에러] python(3) 실행 파일을 찾을 수 없습니다. Python 3.10+ 를 설치하세요."
    exit 1
}

$pyVersion = & $PythonBin --version 2>&1
Write-Host "[sipher setup] profile=$Profile python=$pyVersion"

# venv 생성(이미 있으면 재사용 — 파괴 금지)
# 우선순위: -VenvDir > $env:SIPHER_HOME\.venv > .venv (일반 git clone 호환 유지)
if (-not $VenvDir) {
    if ($env:SIPHER_HOME -and $env:SIPHER_HOME.Trim()) {
        $VenvDir = Join-Path $env:SIPHER_HOME.Trim() ".venv"
    } else {
        $VenvDir = ".venv"
    }
}
if (Test-Path $VenvDir) {
    Write-Host "[sipher setup] 기존 venv 재사용: $VenvDir"
} else {
    Write-Host "[sipher setup] venv 생성: $VenvDir"
    & $PythonBin -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        Write-Error "[에러] venv 생성 실패"
        exit 1
    }
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    # POSIX 레이아웃 대응(WSL 등에서 생성된 venv)
    $VenvPy = Join-Path $VenvDir "bin/python"
}
if (-not (Test-Path $VenvPy)) {
    Write-Error "[에러] venv 안에서 python 실행 파일을 찾지 못했습니다: $VenvDir"
    exit 1
}

Write-Host "[sipher setup] pip 업그레이드"
& $VenvPy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) {
    Write-Error "[에러] pip 업그레이드 실패"
    exit 1
}

Write-Host "[sipher setup] $ReqFile 설치"
& $VenvPy -m pip install -r $ReqFile
if ($LASTEXITCODE -ne 0) {
    Write-Error "[에러] 의존성 설치 실패"
    exit 1
}

function Test-ChromeAvailable {
    if ($env:CHROME_BIN -and (Test-Path -LiteralPath $env:CHROME_BIN)) { return $true }
    if (Get-Command "chrome" -ErrorAction SilentlyContinue) { return $true }
    if (Get-Command "google-chrome" -ErrorAction SilentlyContinue) { return $true }
    $chromePaths = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    foreach ($p in $chromePaths) {
        if ($p -and (Test-Path -LiteralPath $p)) { return $true }
    }
    return $false
}

if ($Browsers) {
    Write-Host "[sipher setup] -Browsers 지정됨 — playwright chromium 설치 시도(threads/facebook용)"
    & $VenvPy -m playwright install chromium
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "[sipher setup] playwright chromium 설치 실패 — 해당 기능은 나중에 필요할 때 '$VenvPy -m playwright install chromium' 를 직접 실행하세요."
    } else {
        Write-Host "[sipher setup] playwright chromium 설치 완료"
    }
} elseif ($Profile -eq "full") {
    if (Test-ChromeAvailable) {
        Write-Host "[sipher setup] 시스템 Google Chrome 발견 — Playwright Chromium 중복 설치 생략 (Threads 등에서 Chrome 채널 사용)"
    } else {
        Write-Host "[sipher setup] Google Chrome 미발견 — playwright bundled chromium 설치 시도(threads/facebook용)"
        & $VenvPy -m playwright install chromium
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "[sipher setup] playwright chromium 설치 실패 — Chrome을 설치하거나 '$VenvPy -m playwright install chromium' 를 직접 실행하세요."
        } else {
            Write-Host "[sipher setup] playwright chromium 설치 완료"
        }
    }
} else {
    Write-Host "[sipher setup] playwright 브라우저 설치 생략(lite 기본, -Browsers로 강제 가능)"
}

Write-Host ""
Write-Host "======================================================================"
Write-Host " sipher setup 완료 (profile=$Profile)"
Write-Host "======================================================================"
Write-Host "필요한 것 체크리스트 (README.ko.md / .env.example 상세):"
Write-Host "  [ ] venv 경로       - $VenvDir (플러그인 사용자는 업데이트 유지를 위해 -VenvDir `"`$HOME\.sipher\.venv`" 권장)"
Write-Host "  [ ] GEMINI_API_KEY  - 무료 비전 OCR(core/llm_free.py). SIPHER_HOME\.env.local(기본 ~/.sipher/.env.local)에 설정(기존 저장소 루트 .env.local 호환)."
Write-Host "  [ ] ffmpeg          - youtube/instagram 포맷 병합·자막 변환·오디오 추출 권장(시스템 패키지)."
if ($Profile -eq "full") {
    Write-Host "  [ ] 로컬 전사 도구  - core/transcribe.py (미설치 시 GROQ_API_KEY 무료 폴백 사용 가능)."
    Write-Host "  [ ] 로그인 설정     - threads(deep 크롤)/facebook/x(로그인 쿠키) 및 instagram(기본 aside CLI 로그인, 미설치·미로그인 시 --collector instaloader 명시)."
}
Write-Host "  [ ] Google Chrome   - 일반 웹 JS 렌더에 필요. threads/facebook은 Chrome이 없으면 playwright chromium으로도 됨(-Browsers로 설치)."
Write-Host ""
Write-Host "없는 도구는 기능이 막히지 않고 정직 라벨로 degrade됩니다(예:"
Write-Host 'conversion_label="skipped_no_tool"). 자세한 내용은 README.ko.md 참조.'
