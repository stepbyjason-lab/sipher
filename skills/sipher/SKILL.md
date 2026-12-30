---
name: sipher
description: Use the installed Sipher plugin to fetch and normalize SNS posts (Threads, Instagram, Facebook, YouTube, TikTok, X, Naver Blog), web articles, or local files (PDF, Office docs, notebooks, archives, images via OCR, audio/video via transcription) into Markdown or JSON.
---

# Sipher Runtime (Claude Code · Codex · Antigravity Shared Plugin)

## Resolving the Plugin Root

This file lives at `<plugin-root>/skills/sipher/SKILL.md`.
The executable Sipher package (`VERSION`, `core/`, `adapters/`) is **`<plugin-root>`** — two directories above this `SKILL.md` file (not a nested `repo/` subdirectory).

Before reporting the installed release, read `<plugin-root>/VERSION`.
Execute the Installed Plugin copy rather than any separate local development worktree unless the user explicitly asks for Sipher development work.

## Running Sipher

`python -m core` expects `<plugin-root>` as the working directory.
Choose the Python interpreter in this order so dependencies survive plugin version updates:

1. `$SIPHER_HOME/.venv` (if `SIPHER_HOME` is set), else `~/.sipher/.venv`
2. `<plugin-root>/.venv` (legacy/checkout compatibility)
3. System `python` / `python3`

If the selected Python raises `ModuleNotFoundError` (or on first install / after a dependency change), run the setup script into the shared venv:

```bash
# POSIX / Bash
bash "<plugin-root>/scripts/setup.sh" lite --venv-dir "${SIPHER_HOME:-$HOME/.sipher}/.venv"
cd "<plugin-root>"
"${SIPHER_HOME:-$HOME/.sipher}/.venv/bin/python" -m core fetch "<URL-or-local-file>" [--out output.md] [--json] [--ocr] [--transcribe]
```

```powershell
# Windows PowerShell
$SipherHome = if ($env:SIPHER_HOME) { $env:SIPHER_HOME } else { "$HOME\.sipher" }
powershell -ExecutionPolicy Bypass -File "<plugin-root>\scripts\setup.ps1" -Profile lite -VenvDir "$SipherHome\.venv"
Set-Location "<plugin-root>"
& "$SipherHome\.venv\Scripts\python.exe" -m core fetch "<URL-or-local-file>" [--out output.md] [--json] [--ocr] [--transcribe]
```

Use `full` instead of `lite` if you need Threads, Facebook, Instagram (`instaloader`), or X.

## Output and Status Semantics

- **Default output** is human-readable Markdown on `stdout` (or saved to `FILE` when `--out FILE` is given). Pass `--json` for the normalized JSON dictionary `{source, platform, body_text, comments[], ocr_text[], transcript, media_paths[], meta}`.
- **Threads progress events** are emitted as JSON Lines on `stderr`. A Threads result with `meta.author_thread.resolution.status == "partial"` is a usable partial collection: preserve the root post and collected author follow-ups, and report `partial_reason` plus `unresolved_candidates`.
- **Non-zero exit codes** (including `root_not_found`, `AuthError` / login required, or security/captcha/account-warning stops) indicate an actual failure. Stop immediately on account warnings, captchas, or login walls; never retry automatically against a warned social account and never present a failure as partial success.
- **Configuration, credentials & shared locks**: `--ocr`, Groq transcription, and authenticated platform adapters use `SIPHER_HOME` (default `~/.sipher/`):
  - `.env.local`: read from `$SIPHER_HOME/.env.local` when `SIPHER_HOME` is set; otherwise `<plugin-root>/.env.local` if present (existing checkout compatibility), else `~/.sipher/.env.local`.
  - `.sipher-auth/`: shared login files, concurrency locks (`facebook-aside.lock`, `instagram-aside.lock`), state files, and newly written `instagram-account-warning.lock` live in `$SIPHER_HOME/.sipher-auth/` (default `~/.sipher/.sipher-auth/`) so plugin updates and multiple agents share the same locks. When `SIPHER_HOME` is unset, both `~/.sipher/.sipher-auth/instagram-account-warning.lock` and `<plugin-root>/.sipher-auth/instagram-account-warning.lock` are checked before any Instagram session request.
  - When no OCR/transcription provider is configured, Sipher records honest `skipped_no_provider` / `skipped_no_tool` labels in `meta` — report that label verbatim rather than claiming enrichment ran.

## Installed Plugin Boundary

- Do not edit files inside `<plugin-root>` to patch or customize Sipher; make code changes only in a dedicated development checkout when explicitly requested.
- Update the plugin only when the user asks, using the host agent's native plugin update flow (`claude plugin`, `codex plugin`, or Antigravity plugin git fast-forward/update), then verify `<plugin-root>/VERSION` and run `python -m core fetch --help` with the shared venv.
