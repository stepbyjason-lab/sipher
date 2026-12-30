"""Facebook Aside MCP: 릴스 댓글 수집 전용 세션 유지형 단일 탭 분할 읽기."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import queue
import random
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from adapters.instagram import aside as _ig_shared
from adapters.tiktok import aside as _tt_shared

_log = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"
PREFIX = "SIPHER_FACEBOOK_MCP:"
# aside mcp repl 1회 한도는 120s. JS 예산과 Python 읽기 대기를 그 안에 둔다.
JS_BUDGET_MS = 85_000
CHUNK_BUDGET_MS = 50_000
RPC_TIMEOUT_SECONDS = 110.0
INIT_TIMEOUT_SECONDS = 30.0
CLOSE_TIMEOUT_SECONDS = 15.0
PANEL_WAIT_MS = 15_000
MORE_POLL_INTERVAL_MS = 200
MORE_IDLE_POLLS = 75
MORE_BUSY_EXTRA_POLLS = 75
MORE_NO_GROWTH_MAX_STRIKES = 2
# aside mcp repl stdout은 약 32,768 UTF-8 바이트에서 절단된다. 여유를 두고 절반 이하로 나눠 넘긴다.
EXTRACT_CHUNK_MAX_BYTES = 16_000

_STOP_KINDS = set(_ig_shared._STOP) | {"redirect_rejected"}
_REEL_TARGET_RE = re.compile(r"^https://www\.facebook\.com/reels?/\d+/?$", re.I)
_TRUNC_MARKER_RE = re.compile(r"truncat|omitted|output limit|too large|\[truncated", re.I)


def _char_kind(ch: str) -> str:
    if not ch:
        return "empty"
    if ch == "{":
        return "open_brace"
    if ch == "}":
        return "close_brace"
    if ch == "[":
        return "open_bracket"
    if ch == "]":
        return "close_bracket"
    if ch == '"':
        return "quote"
    if ch == ",":
        return "comma"
    if ch == ":":
        return "colon"
    if ch == "\\":
        return "backslash"
    if ch == ".":
        return "dot"
    if ch == "…":
        return "ellipsis"
    if ch.isdigit():
        return "digit"
    if ch.isalpha():
        return "alpha"
    return "other"


def diagnose_mcp_raw(
    text: str,
    *,
    error_type: str,
    exc: ValueError | None = None,
) -> dict[str, Any]:
    """파싱 실패 시 익명 구조 정보만 만든다(댓글 본문·작성자·쿠키·원문 문자 0자)."""
    raw = text or ""
    lines = raw.splitlines()
    prefix_idxs = [i for i, line in enumerate(lines) if line.startswith(PREFIX)]
    non_prefix_lines = [line for i, line in enumerate(lines) if i not in prefix_idxs]
    diag: dict[str, Any] = {
        "raw_len": len(raw),
        "raw_bytes_utf8": len(raw.encode("utf-8")),
        "line_count": len(lines),
        "prefix_line_count": len(prefix_idxs),
        "non_prefix_line_count": len(non_prefix_lines),
        "prefix_embedded_midline": (PREFIX in raw) and not prefix_idxs,
        "has_truncation_marker": any(_TRUNC_MARKER_RE.search(line) for line in non_prefix_lines),
        "prefix_line_len": None,
        "after_prefix_kind": None,
        "prefix_line_tail_kind": None,
        "trailing_nonempty_lines_after_prefix": 0,
        "json_error_type": error_type,
        "json_error_pos": getattr(exc, "pos", None),
    }
    if prefix_idxs:
        last_idx = prefix_idxs[-1]
        body = lines[last_idx][len(PREFIX):]
        stripped = body.strip()
        diag["prefix_line_len"] = len(body)
        diag["after_prefix_kind"] = _char_kind(stripped[0] if stripped else "")
        diag["prefix_line_tail_kind"] = _char_kind(stripped[-1] if stripped else "")
        diag["trailing_nonempty_lines_after_prefix"] = sum(1 for line in lines[last_idx + 1:] if line.strip())
    return diag


class _McpParseError(_ig_shared.InstagramAsideError):
    def __init__(self, diag: dict[str, Any], *, cleanup_failed: bool = False):
        super().__init__("parse_error", cleanup_failed=cleanup_failed)
        self.diag = diag


def is_reel_target(url: str) -> bool:
    """정규화된 대상 주소가 Facebook 릴스(/reel/<id>, /reels/<id>)인지 판별한다."""
    return bool(isinstance(url, str) and _REEL_TARGET_RE.fullmatch(url))


def _emit_stage(record: dict[str, Any], stage_log: list[dict[str, Any]] | None) -> None:
    """익명 단계별 시간 기록만 남긴다(댓글 본문·작성자·쿠키·서명 주소 금지)."""
    if stage_log is not None:
        stage_log.append(record)
    _log.info("facebook aside mcp stage: %s", json.dumps(record, ensure_ascii=False))
    print(f"Facebook aside [stage]: {json.dumps(record, ensure_ascii=False)}", file=sys.stderr, flush=True)


def _extract_mcp_json(text: str) -> dict[str, Any]:
    lines = [line for line in (text or "").splitlines() if line.startswith(PREFIX)]
    if not lines:
        raise _McpParseError(diagnose_mcp_raw(text, error_type="NoPrefixLine"))
    try:
        payload = json.loads(lines[-1][len(PREFIX):])
    except ValueError as exc:
        raise _McpParseError(diagnose_mcp_raw(text, error_type=type(exc).__name__, exc=exc)) from exc
    if not isinstance(payload, dict):
        raise _McpParseError(diagnose_mcp_raw(text, error_type="NotObject"))
    return payload


_JS_CHUNK_HELPERS = (
    "  const _utf8Bytes = s => {\n"
    "    let n = 0;\n"
    "    for (let i = 0; i < s.length; i++) {\n"
    "      const c = s.charCodeAt(i);\n"
    "      if (c < 0x80) n += 1;\n"
    "      else if (c < 0x800) n += 2;\n"
    "      else if (c >= 0xD800 && c <= 0xDBFF) { n += 4; i += 1; }\n"
    "      else n += 3;\n"
    "    }\n"
    "    return n;\n"
    "  };\n"
    "  const _packChunk = (list, offset, partOffset, maxBytes) => {\n"
    "    const start = Math.max(0, offset || 0);\n"
    "    if (start >= list.length) {\n"
    "      return {mode: 'items', offset: start, next_offset: list.length, items: [], complete: true};\n"
    "    }\n"
    "    if (partOffset >= 0) {\n"
    "      const raw = JSON.stringify(list[start]);\n"
    "      let end = Math.min(raw.length, partOffset + Math.max(100, Math.floor(maxBytes / 2)));\n"
    "      if (end < raw.length) {\n"
    "        const code = raw.charCodeAt(end - 1);\n"
    "        if (code >= 0xD800 && code <= 0xDBFF) end -= 1;\n"
    "      }\n"
    "      let piece = raw.slice(partOffset, end);\n"
    "      while (piece.length > 1 && _utf8Bytes(JSON.stringify(piece)) > maxBytes) {\n"
    "        let nextLen = Math.max(1, Math.floor(piece.length / 2));\n"
    "        const code = piece.charCodeAt(nextLen - 1);\n"
    "        if (code >= 0xD800 && code <= 0xDBFF && nextLen > 1) nextLen -= 1;\n"
    "        piece = piece.slice(0, nextLen);\n"
    "      }\n"
    "      const nextPart = partOffset + piece.length;\n"
    "      const doneItem = nextPart >= raw.length;\n"
    "      return {\n"
    "        mode: 'item_parts',\n"
    "        item_index: start,\n"
    "        part_offset: partOffset,\n"
    "        next_part_offset: doneItem ? -1 : nextPart,\n"
    "        total_part_chars: raw.length,\n"
    "        part: piece,\n"
    "        next_offset: doneItem ? start + 1 : start,\n"
    "        complete: doneItem && start + 1 >= list.length,\n"
    "      };\n"
    "    }\n"
    "    const batch = [];\n"
    "    let bytes = 2;\n"
    "    let idx = start;\n"
    "    while (idx < list.length) {\n"
    "      const itemStr = JSON.stringify(list[idx]);\n"
    "      const itemBytes = _utf8Bytes(itemStr) + 1;\n"
    "      if (batch.length > 0 && bytes + itemBytes > maxBytes) break;\n"
    "      if (batch.length === 0 && itemBytes > maxBytes) {\n"
    "        return _packChunk(list, idx, 0, maxBytes);\n"
    "      }\n"
    "      batch.push(list[idx]);\n"
    "      bytes += itemBytes;\n"
    "      idx += 1;\n"
    "    }\n"
    "    return {mode: 'items', offset: start, next_offset: idx, next_part_offset: -1, items: batch, complete: idx >= list.length};\n"
    "  };\n"
)


def _build_extract_chunk_script(
    offset: int,
    *,
    part_offset: int = -1,
    chunk_max_bytes: int = EXTRACT_CHUNK_MAX_BYTES,
) -> str:
    cfg = json.dumps({
        "offset": int(offset),
        "partOffset": int(part_offset),
        "maxBytes": int(chunk_max_bytes),
    })
    return (
        "await (async () => {\n"
        f"  const cfg = {cfg};\n"
        "  const st = globalThis.__sipherState;\n"
        "  const emit = obj => console.log(" + json.dumps(PREFIX) + " + JSON.stringify(obj));\n"
        "  if (!st || !Array.isArray(st.lastComments)) { emit({status: 'execution_failed'}); return; }\n"
        "  const _pack = globalThis.__sipherPackChunk;\n"
        "  if (!_pack) { emit({status: 'execution_failed'}); return; }\n"
        "  const ch = _pack(st.lastComments, cfg.offset, cfg.partOffset, cfg.maxBytes);\n"
        "  emit({status: 'ok', total_comments: st.lastComments.length, chunk: ch});\n"
        "})();"
    )


def _extract_js_source() -> str:
    return Path(__file__).with_name("aside_extract.js").read_text(encoding="utf-8")


def _build_bootstrap_and_open_script(url: str, *, js_budget_ms: int = JS_BUDGET_MS) -> str:
    base = _extract_js_source().replace(
        "__SIPHER_TARGET_JSON__",
        json.dumps({"mcp_mode": "bootstrap"}),
    )
    return (
        "await (async () => {\n"
        "  await (async () => {\n"
        f"{base}\n"
        "  })();\n"
        "  const _readPage = globalThis.__sipherFb.readPage;\n"
        "  const _nap = globalThis.__sipherFb.nap;\n"
        "  const stages = [];\n"
        "  const started = Date.now();\n"
        f"  const budgetMs = {int(js_budget_ms)};\n"
        f"  const targetUrl = {json.dumps(url)};\n"
        "  const emit = obj => console.log(" + json.dumps(PREFIX) + " + JSON.stringify(obj));\n"
        "  let _tab = null;\n"
        "  const tOpen = Date.now();\n"
        "  try {\n"
        "    _tab = await openTab(targetUrl, {waitUntil: 'domcontentloaded'});\n"
        "    globalThis.__sipherTab = _tab;\n"
        "    globalThis.__sipherState = {\n"
        "      openedAt: Date.now(),\n"
        "      sortSwitched: false,\n"
        "      moreClicks: 0,\n"
        "      moreNoGrowthClicks: 0,\n"
        "      stoppedNoGrowth: false,\n"
        "      panelReady: false,\n"
        "      panelNotReady: false,\n"
        "      expectPath: '',\n"
        "      bodyHint: '',\n"
        "    };\n"
        "    stages.push({stage: 'openTab', elapsed_ms: Date.now() - tOpen});\n"
        "  } catch (_) {\n"
        "    stages.push({stage: 'openTab', elapsed_ms: Date.now() - tOpen});\n"
        "    emit({status: 'timeout', tab_opened: false, cleanup_failed: true, stages});\n"
        "    return;\n"
        "  }\n"
        "  const tGate = Date.now();\n"
        "  let gate = {status: 'timeout'};\n"
        "  try { gate = await _tab.evaluate(_readPage, {mode: 'post', quick: true}); } catch (_) {}\n"
        "  stages.push({stage: 'gate', elapsed_ms: Date.now() - tGate, status: (gate && gate.status) || 'timeout'});\n"
        "  if (gate && !['ok', 'timeout'].includes(gate.status)) {\n"
        "    emit({status: gate.status, tab_opened: true, stages});\n"
        "    return;\n"
        "  }\n"
        "  const tRead = Date.now();\n"
        "  const readAttempts = [];\n"
        "  let last = {status: 'timeout'};\n"
        "  for (let i = 0; i < 3 && (!i || Date.now() - started < budgetMs); i++) {\n"
        "    let sleepMs = 0;\n"
        "    if (i) { const tSleep = Date.now(); await _nap(1000); sleepMs = Date.now() - tSleep; }\n"
        "    const tAttempt = Date.now();\n"
        "    try { last = await _tab.evaluate(_readPage, {mode: 'post', comments: true}); }\n"
        "    catch (_) { last = {status: 'timeout'}; }\n"
        "    const stName = (last && last.status) || 'data_unavailable';\n"
        "    readAttempts.push({try_index: i + 1, sleep_ms: sleepMs, elapsed_ms: Date.now() - tAttempt, status: stName});\n"
        "    if (last && !['timeout', 'data_unavailable'].includes(last.status)) break;\n"
        "  }\n"
        "  stages.push({stage: 'readPost', elapsed_ms: Date.now() - tRead, read_tries: readAttempts.length, attempts: readAttempts});\n"
        "  if (!last || last.status !== 'ok') {\n"
        "    emit({status: (last && last.status) || 'data_unavailable', tab_opened: true, stages});\n"
        "    return;\n"
        "  }\n"
        "  let expectPath = '';\n"
        "  try { expectPath = new URL(last.final_url).pathname; } catch (_) {}\n"
        "  const isReel = /^\\/reels?\\/\\d+\\/?$/i.test(expectPath);\n"
        "  globalThis.__sipherState.expectPath = expectPath;\n"
        "  globalThis.__sipherState.bodyHint = last.body_text || '';\n"
        "  emit({status: 'ok', tab_opened: true, is_reel: isReel, post: last, stages});\n"
        "})();"
    )


def _build_reel_step_script(
    phase: str,
    *,
    limit: int | None,
    js_budget_ms: int = JS_BUDGET_MS,
    chunk_budget_ms: int = CHUNK_BUDGET_MS,
    panel_wait_ms: int = PANEL_WAIT_MS,
    pace_more_ms: tuple[int, int] = (500, 1200),
    pace_reply_ms: tuple[int, int] = (300, 700),
    chunk_max_bytes: int = EXTRACT_CHUNK_MAX_BYTES,
    more_poll_ms: int = MORE_POLL_INTERVAL_MS,
    more_idle_polls: int = MORE_IDLE_POLLS,
    more_busy_extra_polls: int = MORE_BUSY_EXTRA_POLLS,
) -> str:
    cfg = json.dumps({
        "phase": phase,
        "limit": limit,
        "jsBudgetMs": int(js_budget_ms),
        "chunkBudgetMs": int(chunk_budget_ms),
        "panelWaitMs": int(panel_wait_ms),
        "paceMoreMs": list(pace_more_ms),
        "paceReplyMs": list(pace_reply_ms),
        "chunkMaxBytes": int(chunk_max_bytes),
        "morePollMs": int(more_poll_ms),
        "moreIdlePolls": int(more_idle_polls),
        "moreBusyExtraPolls": int(more_busy_extra_polls),
        "moreMaxNoGrowth": int(MORE_NO_GROWTH_MAX_STRIKES),
    })
    return (
        "await (async () => {\n"
        f"  const cfg = {cfg};\n"
        "  const {reelActionPage, nap, pick} = globalThis.__sipherFb;\n"
        "  const tab = globalThis.__sipherTab;\n"
        "  const st = globalThis.__sipherState;\n"
        "  const emit = obj => console.log(" + json.dumps(PREFIX) + " + JSON.stringify(obj));\n"
        "  if (!tab || !st) { emit({status: 'execution_failed', stages: []}); return; }\n"
        f"{_JS_CHUNK_HELPERS}"
        "  globalThis.__sipherPackChunk = _packChunk;\n"
        "  const stages = [];\n"
        "  const callStarted = Date.now();\n"
        "  const hasCallTime = () => Date.now() - callStarted < Math.max(1000, cfg.jsBudgetMs - 8000);\n"
        "  const hasChunkTime = () => Date.now() - callStarted < cfg.chunkBudgetMs && hasCallTime();\n"
        "  const callReel = async (op, extra = {}) => {\n"
        "    try {\n"
        "      return await tab.evaluate(reelActionPage, {op, expectPath: st.expectPath, bodyHint: st.bodyHint, ...extra});\n"
        "    } catch (_) {\n"
        "      return {evalError: true};\n"
        "    }\n"
        "  };\n"
        "  const runExtract = async (extra = {}) => {\n"
        "    const tExt = Date.now();\n"
        "    const ext = await callReel('extract', {limit: cfg.limit, ...extra});\n"
        "    stages.push({stage: 'extract', elapsed_ms: Date.now() - tExt});\n"
        "    if (!ext || !ext.panel || !Array.isArray(ext.comments)) return ext;\n"
        "    st.lastComments = ext.comments;\n"
        "    const firstChunk = _packChunk(ext.comments, 0, -1, cfg.chunkMaxBytes);\n"
        "    return {\n"
        "      panel: true,\n"
        "      comments_state: ext.comments_state,\n"
        "      comments_meta: ext.comments_meta,\n"
        "      chunked: true,\n"
        "      total_comments: ext.comments.length,\n"
        "      chunk: firstChunk,\n"
        "    };\n"
        "  };\n"
        "  const metaFields = () => ({\n"
        "    sort_switched: Boolean(st.sortSwitched),\n"
        "    more_clicks: st.moreClicks || 0,\n"
        "    stopped_no_growth: Boolean(st.stoppedNoGrowth),\n"
        "  });\n"
        "  if (cfg.phase === 'open') {\n"
        "    const tWait = Date.now();\n"
        "    let opened = await callReel('open');\n"
        "    if (opened.stop) { stages.push({stage: 'panelWait', elapsed_ms: Date.now() - tWait, open_attempts: 1, open_clicked: false}); emit({status: opened.stop, stages}); return; }\n"
        "    if (opened.navigatedAway) { stages.push({stage: 'panelWait', elapsed_ms: Date.now() - tWait, open_attempts: 1, open_clicked: false}); emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: false, stages}); return; }\n"
        "    let openAttempts = 1;\n"
        "    let openClicked = Boolean(opened.clicked);\n"
        "    if (!opened.ready) {\n"
        "      const waitStart = Date.now();\n"
        "      while (hasCallTime() && Date.now() - waitStart < cfg.panelWaitMs) {\n"
        "        await nap(250);\n"
        "        const op = (openClicked || opened.panel) ? 'checkPanel' : 'open';\n"
        "        if (op === 'open') openAttempts += 1;\n"
        "        const next = await callReel(op);\n"
        "        if (next.stop) { stages.push({stage: 'panelWait', elapsed_ms: Date.now() - tWait, open_attempts: openAttempts, open_clicked: openClicked}); emit({status: next.stop, stages}); return; }\n"
        "        if (next.navigatedAway) { stages.push({stage: 'panelWait', elapsed_ms: Date.now() - tWait, open_attempts: openAttempts, open_clicked: openClicked}); emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: false, stages}); return; }\n"
        "        if (next.evalError) continue;\n"
        "        if (next.clicked) openClicked = true;\n"
        "        opened = next;\n"
        "        if (opened.panel && opened.ready) break;\n"
        "      }\n"
        "    }\n"
        "    stages.push({stage: 'panelWait', elapsed_ms: Date.now() - tWait, panel_ready: Boolean(opened.ready), open_attempts: openAttempts, open_clicked: openClicked});\n"
        "    if (!opened.panel) {\n"
        "      emit({status: 'ok', phase: 'done', done_reason: 'panel_missing', panel_present: false, stages});\n"
        "      return;\n"
        "    }\n"
        "    if (!opened.ready) {\n"
        "      st.panelNotReady = true;\n"
        "      const ext = await runExtract({stoppedNoGrowth: false, budgetStopped: !hasCallTime(), panelNotReady: true});\n"
        "      if (ext.stop) { emit({status: ext.stop, stages}); return; }\n"
        "      if (ext.navigatedAway) { emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "      emit({status: 'ok', phase: 'done', done_reason: 'panel_not_ready', panel_present: true, panel_ready: false, extract: ext, ...metaFields(), stages});\n"
        "      return;\n"
        "    }\n"
        "    st.panelReady = true;\n"
        "    const tSort = Date.now();\n"
        "    const sortClick = await callReel('clickSort');\n"
        "    if (sortClick.stop) { stages.push({stage: 'clickSort', elapsed_ms: Date.now() - tSort}); emit({status: sortClick.stop, stages}); return; }\n"
        "    if (sortClick.navigatedAway) { stages.push({stage: 'clickSort', elapsed_ms: Date.now() - tSort}); emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "    if (sortClick.clicked) {\n"
        "      for (let i = 0; i < 8 && hasCallTime(); i++) {\n"
        "        await nap(120);\n"
        "        const picked = await callReel('pickSortAll');\n"
        "        if (picked.stop) { stages.push({stage: 'clickSort', elapsed_ms: Date.now() - tSort}); emit({status: picked.stop, stages}); return; }\n"
        "        if (picked.navigatedAway) { stages.push({stage: 'clickSort', elapsed_ms: Date.now() - tSort}); emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "        if (picked.picked) {\n"
        "          st.sortSwitched = true;\n"
        "          for (let w = 0; w < 12 && hasCallTime(); w++) {\n"
        "            await nap(120);\n"
        "            const cur = await callReel('count');\n"
        "            if (cur.stop) { stages.push({stage: 'clickSort', elapsed_ms: Date.now() - tSort}); emit({status: cur.stop, stages}); return; }\n"
        "            if (cur.navigatedAway || cur.evalError || !cur.loading) break;\n"
        "          }\n"
        "          break;\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "    stages.push({stage: 'clickSort', elapsed_ms: Date.now() - tSort, sort_switched: Boolean(st.sortSwitched)});\n"
        "    const ext = await runExtract({stoppedNoGrowth: false, budgetStopped: false});\n"
        "    if (ext.stop) { emit({status: ext.stop, stages}); return; }\n"
        "    if (ext.navigatedAway) { emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "    const cm = (ext && ext.comments_meta) || {};\n"
        "    let nextPhase = 'done';\n"
        "    let doneReason = 'exhausted';\n"
        "    if (cfg.limit != null && (cm.top_level_count || 0) >= cfg.limit) { nextPhase = 'done'; doneReason = 'limit_reached'; }\n"
        "    else if (cm.has_more_button) { nextPhase = 'more'; doneReason = null; }\n"
        "    else if (cfg.limit == null && (cm.collapsed_reply_threads || 0) > 0) { nextPhase = 'reply'; doneReason = null; }\n"
        "    emit({status: 'ok', phase: nextPhase, done_reason: doneReason, panel_present: true, panel_ready: true, extract: ext, ...metaFields(), stages});\n"
        "    return;\n"
        "  }\n"
        "  if (cfg.phase === 'more') {\n"
        "    const probeMore = async () => {\n"
        "      try {\n"
        "        return await tab.evaluate(() => {\n"
        "          const comp = document.querySelector('div[role=\"complementary\"]');\n"
        "          if (!comp) return {panel: false, total: 0, loading: false, hasSpinner: false, btnStillPresent: false, panelShown: null, panelTotal: null};\n"
        "          const visible = el => Boolean(el) && Boolean(el.getClientRects) && el.getClientRects().length > 0;\n"
        "          const all = (sel, root = document) => [...(root ? root.querySelectorAll(sel) : [])];\n"
        "          const loadRe = /읽어들이는\\s*중|loading/i;\n"
        "          const moreRe = /^(?:댓글\\s*(?:[\\d,]+\\s*개\\s*)?더\\s*보기|이전\\s*댓글\\s*(?:더\\s*)?보기|(?:View|See)\\s+(?:more|previous)\\s+comments(?:\\s*\\([\\d,]+\\))?)$/i;\n"
        "          const counterRe = /^(?:\\d[\\d,]*\\s*개\\s*중\\s*\\d[\\d,]*\\s*개|\\d[\\d,]*\\s+of\\s+\\d[\\d,]*)$/i;\n"
        "          const safeBtn = btn => visible(btn) && !btn.closest('[role=\"article\"], a[href]') && !(btn.querySelector && btn.querySelector('a[href]'));\n"
        "          let total = 0;\n"
        "          let loading = false;\n"
        "          for (const a of all('[role=\"article\"]', comp)) {\n"
        "            const aria = ((a.getAttribute && a.getAttribute('aria-label')) || '').trim();\n"
        "            const txt = (a.innerText || '').trim();\n"
        "            if ((a.getAttribute && a.getAttribute('role') === 'status') || loadRe.test(aria) || loadRe.test(txt)) {\n"
        "              loading = true;\n"
        "              continue;\n"
        "            }\n"
        "            if (!txt) continue;\n"
        "            total += 1;\n"
        "          }\n"
        "          const hasSpinner = all('[role=\"progressbar\"], [aria-busy=\"true\"]', comp).some(visible);\n"
        "          const btnStillPresent = all('[role=\"button\"], button', comp).some(btn => {\n"
        "            if (!safeBtn(btn)) return false;\n"
        "            return moreRe.test((btn.innerText || '').replace(/\\s+/g, ' ').trim());\n"
        "          });\n"
        "          let panelShown = null;\n"
        "          let panelTotal = null;\n"
        "          for (const el of all('span, div', comp)) {\n"
        "            if (el.children && el.children.length !== 0) continue;\n"
        "            if (el.closest && el.closest('[role=\"article\"], [role=\"button\"], button')) continue;\n"
        "            const t = (el.innerText || '').trim();\n"
        "            if (!counterRe.test(t)) continue;\n"
        "            let m = /(\\d[\\d,]*)\\s*개\\s*중\\s*(\\d[\\d,]*)\\s*개/.exec(t);\n"
        "            if (m) { panelTotal = Number(m[1].replace(/,/g, '')); panelShown = Number(m[2].replace(/,/g, '')); }\n"
        "            else {\n"
        "              m = /(\\d[\\d,]*)\\s+of\\s+(\\d[\\d,]*)/i.exec(t);\n"
        "              if (m) { panelShown = Number(m[1].replace(/,/g, '')); panelTotal = Number(m[2].replace(/,/g, '')); }\n"
        "            }\n"
        "          }\n"
        "          return {panel: true, total, loading, hasSpinner, btnStillPresent, panelShown, panelTotal};\n"
        "        });\n"
        "      } catch (_) {\n"
        "        return {evalError: true};\n"
        "      }\n"
        "    };\n"
        "    const packClickDetails = arr => {\n"
        "      if (arr.length <= 16) return {click_details: arr, click_details_omitted: 0};\n"
        "      return {click_details: arr.slice(0, 8).concat(arr.slice(arr.length - 8)), click_details_omitted: arr.length - 16};\n"
        "    };\n"
        "    const tMore = Date.now();\n"
        "    let chunkClicks = 0;\n"
        "    let moreDone = false;\n"
        "    let reachedLimit = false;\n"
        "    let waitedBudgetOut = false;\n"
        "    const clickDetails = [];\n"
        "    const idlePolls = Math.max(1, cfg.moreIdlePolls);\n"
        "    const maxPolls = idlePolls + Math.max(0, cfg.moreBusyExtraPolls);\n"
        "    while (hasChunkTime()) {\n"
        "      if (chunkClicks > 0 && cfg.paceMoreMs[1] > 0) await nap(pick(cfg.paceMoreMs));\n"
        "      const beforeProbe = await probeMore();\n"
        "      const step = await callReel('clickMore', {limit: cfg.limit});\n"
        "      if (step.stop) { stages.push({stage: 'clickMore', elapsed_ms: Date.now() - tMore, clicks: chunkClicks, ...packClickDetails(clickDetails)}); emit({status: step.stop, stages}); return; }\n"
        "      if (step.navigatedAway) { stages.push({stage: 'clickMore', elapsed_ms: Date.now() - tMore, clicks: chunkClicks, ...packClickDetails(clickDetails)}); emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "      if (step.reachedLimit) { reachedLimit = true; moreDone = true; break; }\n"
        "      if (step.evalError || !step.clicked) { moreDone = true; break; }\n"
        "      const beforeTotal = step.total || 0;\n"
        "      const beforeShown = (!beforeProbe.evalError && beforeProbe.panel) ? beforeProbe.panelShown : null;\n"
        "      const isRetry = (st.moreNoGrowthClicks || 0) > 0;\n"
        "      st.moreClicks = (st.moreClicks || 0) + 1;\n"
        "      chunkClicks += 1;\n"
        "      const tWait = Date.now();\n"
        "      let grew = false;\n"
        "      let polls = 0;\n"
        "      let evalErrors = 0;\n"
        "      let sawSpinner = Boolean(!beforeProbe.evalError && beforeProbe.hasSpinner);\n"
        "      let sawLoading = Boolean(!beforeProbe.evalError && beforeProbe.loading);\n"
        "      let lastCur = {total: beforeTotal, loading: false};\n"
        "      let navigatedAway = false;\n"
        "      for (let i = 0; i < maxPolls && hasCallTime(); i++) {\n"
        "        await nap(cfg.morePollMs);\n"
        "        polls += 1;\n"
        "        const cur = await callReel('count');\n"
        "        if (cur.stop) { stages.push({stage: 'clickMore', elapsed_ms: Date.now() - tMore, clicks: chunkClicks, ...packClickDetails(clickDetails)}); emit({status: cur.stop, stages}); return; }\n"
        "        if (cur.navigatedAway) { navigatedAway = true; break; }\n"
        "        if (cur.evalError) { evalErrors += 1; continue; }\n"
        "        lastCur = cur;\n"
        "        if (cur.loading) sawLoading = true;\n"
        "        if ((cur.total || 0) > beforeTotal && !cur.loading) { grew = true; break; }\n"
        "        if (i + 1 >= idlePolls && !cur.loading) {\n"
        "          const midProbe = await probeMore();\n"
        "          if (!midProbe.evalError && midProbe.panel) {\n"
        "            if (midProbe.hasSpinner) sawSpinner = true;\n"
        "            if (midProbe.loading) sawLoading = true;\n"
        "            const shownGrew = beforeShown != null && midProbe.panelShown != null && midProbe.panelShown > beforeShown;\n"
        "            if (((midProbe.total || 0) > beforeTotal || shownGrew) && !midProbe.loading) { grew = true; break; }\n"
        "            if (!midProbe.hasSpinner && !midProbe.loading) break;\n"
        "          } else if (midProbe.evalError) {\n"
        "            evalErrors += 1;\n"
        "            break;\n"
        "          } else {\n"
        "            break;\n"
        "          }\n"
        "        }\n"
        "      }\n"
        "      if (navigatedAway) {\n"
        "        stages.push({stage: 'clickMore', elapsed_ms: Date.now() - tMore, clicks: chunkClicks, ...packClickDetails(clickDetails)});\n"
        "        emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages});\n"
        "        return;\n"
        "      }\n"
        "      const afterProbe = await probeMore();\n"
        "      const afterOk = !afterProbe.evalError && afterProbe.panel;\n"
        "      const afterCount = afterOk ? (afterProbe.total || 0) : (lastCur.total || 0);\n"
        "      const afterShown = afterOk ? afterProbe.panelShown : null;\n"
        "      const panelTotal = afterOk ? afterProbe.panelTotal : ((!beforeProbe.evalError && beforeProbe.panel) ? beforeProbe.panelTotal : null);\n"
        "      const hasSpinner = afterOk ? Boolean(afterProbe.hasSpinner) : false;\n"
        "      const btnStillPresent = afterOk ? Boolean(afterProbe.btnStillPresent) : null;\n"
        "      if (hasSpinner) sawSpinner = true;\n"
        "      if (afterOk && afterProbe.loading) sawLoading = true;\n"
        "      if (!grew && afterOk) {\n"
        "        const shownGrew = beforeShown != null && afterShown != null && afterShown > beforeShown;\n"
        "        if ((afterCount > beforeTotal || shownGrew) && !afterProbe.loading) grew = true;\n"
        "      }\n"
        "      const waitMs = Date.now() - tWait;\n"
        "      let exitReason = 'grew';\n"
        "      if (grew) {\n"
        "        st.moreNoGrowthClicks = 0;\n"
        "      } else if (!hasCallTime()) {\n"
        "        waitedBudgetOut = true;\n"
        "        exitReason = 'budget_out';\n"
        "      } else if (!afterOk && !afterProbe.evalError) {\n"
        "        moreDone = true;\n"
        "        st.stoppedNoGrowth = true;\n"
        "        exitReason = 'panel_missing';\n"
        "      } else if (btnStillPresent === true && (st.moreNoGrowthClicks || 0) + 1 < cfg.moreMaxNoGrowth) {\n"
        "        st.moreNoGrowthClicks = (st.moreNoGrowthClicks || 0) + 1;\n"
        "        exitReason = 'no_growth_retry';\n"
        "      } else {\n"
        "        st.moreNoGrowthClicks = (st.moreNoGrowthClicks || 0) + 1;\n"
        "        st.stoppedNoGrowth = true;\n"
        "        moreDone = true;\n"
        "        exitReason = btnStillPresent === true ? 'no_growth_stopped' : (btnStillPresent === false ? 'no_growth_btn_gone' : 'eval_error');\n"
        "      }\n"
        "      clickDetails.push({\n"
        "        attempt: chunkClicks,\n"
        "        isRetry,\n"
        "        beforeCount: beforeTotal,\n"
        "        afterCount,\n"
        "        beforeShown,\n"
        "        afterShown,\n"
        "        panelTotal,\n"
        "        waitMs,\n"
        "        polls,\n"
        "        evalErrors,\n"
        "        hasSpinner,\n"
        "        sawSpinner,\n"
        "        sawLoading,\n"
        "        btnStillPresent,\n"
        "        grew,\n"
        "        exitReason,\n"
        "      });\n"
        "      if (waitedBudgetOut || moreDone) break;\n"
        "    }\n"
        "    stages.push({stage: 'clickMore', elapsed_ms: Date.now() - tMore, clicks: chunkClicks, stopped_no_growth: Boolean(st.stoppedNoGrowth), ...packClickDetails(clickDetails)});\n"
        "    const ext = await runExtract({stoppedNoGrowth: Boolean(st.stoppedNoGrowth), budgetStopped: false});\n"
        "    if (ext.stop) { emit({status: ext.stop, stages}); return; }\n"
        "    if (ext.navigatedAway) { emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "    const cm = (ext && ext.comments_meta) || {};\n"
        "    let nextPhase = 'more';\n"
        "    let doneReason = null;\n"
        "    if (reachedLimit || (cfg.limit != null && (cm.top_level_count || 0) >= cfg.limit)) { nextPhase = 'done'; doneReason = 'limit_reached'; }\n"
        "    else if (waitedBudgetOut && cm.has_more_button) { nextPhase = 'more'; doneReason = null; }\n"
        "    else if (moreDone || !cm.has_more_button) {\n"
        "      if (cfg.limit == null && (cm.collapsed_reply_threads || 0) > 0) { nextPhase = 'reply'; doneReason = null; }\n"
        "      else { nextPhase = 'done'; doneReason = st.stoppedNoGrowth ? 'stopped_no_growth' : 'exhausted'; }\n"
        "    }\n"
        "    emit({status: 'ok', phase: nextPhase, done_reason: doneReason, panel_present: true, panel_ready: true, extract: ext, ...metaFields(), stages});\n"
        "    return;\n"
        "  }\n"
        "  if (cfg.phase === 'reply') {\n"
        "    const tRep = Date.now();\n"
        "    let chunkClicks = 0;\n"
        "    let noGrowthClicks = 0;\n"
        "    let replyDone = false;\n"
        "    while (hasChunkTime()) {\n"
        "      if (chunkClicks > 0 && cfg.paceReplyMs[1] > 0) await nap(pick(cfg.paceReplyMs));\n"
        "      const beforeSnap = await callReel('count');\n"
        "      if (beforeSnap.stop) { stages.push({stage: 'clickReply', elapsed_ms: Date.now() - tRep, clicks: chunkClicks}); emit({status: beforeSnap.stop, stages}); return; }\n"
        "      if (beforeSnap.navigatedAway) { stages.push({stage: 'clickReply', elapsed_ms: Date.now() - tRep, clicks: chunkClicks}); emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "      const step = await callReel('clickReply');\n"
        "      if (step.stop) { stages.push({stage: 'clickReply', elapsed_ms: Date.now() - tRep, clicks: chunkClicks}); emit({status: step.stop, stages}); return; }\n"
        "      if (step.navigatedAway) { stages.push({stage: 'clickReply', elapsed_ms: Date.now() - tRep, clicks: chunkClicks}); emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "      if (step.evalError || !step.clicked) { replyDone = true; break; }\n"
        "      const beforeTotal = Math.max(beforeSnap.total || 0, step.articles || 0);\n"
        "      chunkClicks += 1;\n"
        "      let grew = false;\n"
        "      for (let i = 0; i < 15 && hasCallTime(); i++) {\n"
        "        await nap(100);\n"
        "        const cur = await callReel('count');\n"
        "        if (cur.stop) { stages.push({stage: 'clickReply', elapsed_ms: Date.now() - tRep, clicks: chunkClicks}); emit({status: cur.stop, stages}); return; }\n"
        "        if (cur.navigatedAway || cur.evalError) { replyDone = true; break; }\n"
        "        if ((cur.total || 0) > beforeTotal && !cur.loading) { grew = true; break; }\n"
        "      }\n"
        "      if (replyDone) break;\n"
        "      if (grew) {\n"
        "        noGrowthClicks = 0;\n"
        "      } else if (hasCallTime()) {\n"
        "        noGrowthClicks += 1;\n"
        "        if (noGrowthClicks >= 2) {\n"
        "          st.stoppedNoGrowth = true;\n"
        "          replyDone = true;\n"
        "          break;\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "    stages.push({stage: 'clickReply', elapsed_ms: Date.now() - tRep, clicks: chunkClicks, stopped_no_growth: Boolean(st.stoppedNoGrowth)});\n"
        "    const ext = await runExtract({stoppedNoGrowth: Boolean(st.stoppedNoGrowth), budgetStopped: false});\n"
        "    if (ext.stop) { emit({status: ext.stop, stages}); return; }\n"
        "    if (ext.navigatedAway) { emit({status: 'ok', phase: 'done', done_reason: 'navigated_away', panel_present: true, stages}); return; }\n"
        "    const cm = (ext && ext.comments_meta) || {};\n"
        "    let nextPhase = 'reply';\n"
        "    let doneReason = null;\n"
        "    if (replyDone || (cm.collapsed_reply_threads || 0) === 0) {\n"
        "      nextPhase = 'done';\n"
        "      doneReason = st.stoppedNoGrowth ? 'stopped_no_growth' : 'exhausted';\n"
        "    }\n"
        "    emit({status: 'ok', phase: nextPhase, done_reason: doneReason, panel_present: true, panel_ready: true, extract: ext, ...metaFields(), stages});\n"
        "    return;\n"
        "  }\n"
        "  emit({status: 'execution_failed', stages});\n"
        "})();"
    )


def _build_close_tab_script() -> str:
    return (
        "await (async () => {\n"
        "  const t0 = Date.now();\n"
        "  let hadTab = false;\n"
        "  let closed = false;\n"
        "  if (globalThis.__sipherTab) {\n"
        "    hadTab = true;\n"
        "    try {\n"
        "      await closeTab(globalThis.__sipherTab);\n"
        "      globalThis.__sipherTab = null;\n"
        "      globalThis.__sipherState = null;\n"
        "      closed = true;\n"
        "    } catch (_) {\n"
        "      closed = false;\n"
        "    }\n"
        "  } else {\n"
        "    closed = true;\n"
        "  }\n"
        "  console.log(" + json.dumps(PREFIX) + " + JSON.stringify({had_tab: hadTab, closed, elapsed_ms: Date.now() - t0}));\n"
        "})();"
    )


class AsideMcpSession:
    """단일 `aside mcp` stdio JSON-RPC 프로세스 세션. 본인 PID만 관리·종료한다."""

    def __init__(
        self,
        command: list[str] | None = None,
        *,
        init_timeout: float = INIT_TIMEOUT_SECONDS,
        rpc_timeout: float = RPC_TIMEOUT_SECONDS,
        close_timeout: float = CLOSE_TIMEOUT_SECONDS,
    ):
        self._command = command
        self._init_timeout = init_timeout
        self._rpc_timeout = rpc_timeout
        self._close_timeout = close_timeout
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._req_id = 0
        self._started = False
        self.tab_opened = False
        self.tab_open_unknown = False
        self.tab_closed = False

    def _needs_cleanup_warning(self) -> bool:
        return (self.tab_opened or self.tab_open_unknown) and not self.tab_closed

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _resolve_command(self) -> list[str]:
        if self._command is not None:
            return list(self._command)
        try:
            exe = _tt_shared._executable()
        except _tt_shared.AsideError as exc:
            raise _ig_shared.InstagramAsideError("installation_missing") from exc
        return [exe, "mcp"]

    def _pump_stdout(self, stream) -> None:
        try:
            for line in stream:
                self._lines.put(line)
        except Exception:
            pass
        finally:
            self._lines.put(None)

    def _drain_stderr(self, stream) -> None:
        try:
            for _ in stream:
                pass
        except Exception:
            pass

    def _send(self, msg: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise _ig_shared.InstagramAsideError("execution_failed", cleanup_failed=self._needs_cleanup_warning())
        try:
            self._proc.stdin.write(json.dumps(msg) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            raise _ig_shared.InstagramAsideError("execution_failed", cleanup_failed=self._needs_cleanup_warning()) from exc

    def _recv(self, expected_id: int, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.05, timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _ig_shared.InstagramAsideError("timeout", cleanup_failed=self._needs_cleanup_warning())
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty as exc:
                raise _ig_shared.InstagramAsideError("timeout", cleanup_failed=self._needs_cleanup_warning()) from exc
            if line is None:
                raise _ig_shared.InstagramAsideError("execution_failed", cleanup_failed=self._needs_cleanup_warning())
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except ValueError:
                continue
            if isinstance(obj, dict) and obj.get("id") == expected_id:
                return obj

    def _call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        self._req_id += 1
        req_id = self._req_id
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)
        return self._recv(req_id, self._rpc_timeout if timeout is None else timeout)

    def start(self) -> int:
        cmd = self._resolve_command()
        t0 = time.monotonic()
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                shell=False,
            )
        except FileNotFoundError as exc:
            raise _ig_shared.InstagramAsideError("installation_missing") from exc
        except OSError as exc:
            raise _ig_shared.InstagramAsideError("execution_failed") from exc

        threading.Thread(target=self._pump_stdout, args=(self._proc.stdout,), daemon=True).start()
        threading.Thread(target=self._drain_stderr, args=(self._proc.stderr,), daemon=True).start()

        resp = self._call(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "sipher-fb-aside", "version": "0.1.0"},
            },
            timeout=self._init_timeout,
        )
        if "error" in resp:
            raise _ig_shared.InstagramAsideError("execution_failed")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._started = True
        return round((time.monotonic() - t0) * 1000)

    def repl(self, code: str, *, timeout: float | None = None) -> str:
        resp = self._call(
            "tools/call",
            {"name": "repl", "arguments": {"code": code}},
            timeout=self._rpc_timeout if timeout is None else timeout,
        )
        if "error" in resp:
            raise _ig_shared.InstagramAsideError("execution_failed", cleanup_failed=self._needs_cleanup_warning())
        result = resp.get("result")
        if not isinstance(result, dict):
            raise _ig_shared.InstagramAsideError("parse_error", cleanup_failed=self._needs_cleanup_warning())
        if result.get("isError"):
            raise _ig_shared.InstagramAsideError("execution_failed", cleanup_failed=self._needs_cleanup_warning())
        content = result.get("content") or []
        if not isinstance(content, list):
            raise _ig_shared.InstagramAsideError("parse_error", cleanup_failed=self._needs_cleanup_warning())
        texts = [item.get("text", "") for item in content if isinstance(item, dict) and item.get("type") == "text"]
        return "\n".join(texts)

    def close(self, *, close_tab_code: str | None = None) -> dict[str, Any]:
        close_ms = 0
        tab_closed = self.tab_closed or (not self.tab_opened and not self.tab_open_unknown)
        if self._started and not self.tab_closed and self.is_alive:
            t0 = time.monotonic()
            try:
                out = self.repl(close_tab_code or _build_close_tab_script(), timeout=self._close_timeout)
                payload = _extract_mcp_json(out)
                if payload.get("closed") is True and (payload.get("had_tab") is True or not self.tab_open_unknown):
                    tab_closed = True
                    self.tab_closed = True
                    self.tab_open_unknown = False
                elif self.tab_opened or self.tab_open_unknown:
                    tab_closed = False
            except Exception:
                if self.tab_opened or self.tab_open_unknown:
                    tab_closed = False
            close_ms = round((time.monotonic() - t0) * 1000)

        pid = self.pid
        if self._proc is not None:
            try:
                if self._proc.stdin is not None:
                    self._proc.stdin.close()
            except Exception:
                pass
            if self._proc.poll() is None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=5)
                except Exception:
                    try:
                        self._proc.kill()
                        self._proc.wait(timeout=5)
                    except Exception:
                        pass
        pid_alive = self.is_alive
        return {"tab_closed": tab_closed, "close_ms": close_ms, "pid": pid, "pid_alive": pid_alive}


def _empty_unavailable_meta(*, panel_present: bool, more_clicks: int = 0,
                            stopped_no_growth: bool = False, sort_switched: bool = False) -> dict[str, Any]:
    return {
        "panel_present": panel_present,
        "panel_counter_text": None,
        "panel_shown_count": None,
        "panel_total_count": None,
        "button_comment_count": None,
        "has_more_button": False,
        "top_level_count": 0,
        "expanded_reply_count": 0,
        "collapsed_reply_threads": 0,
        "more_clicks": more_clicks,
        "stopped_no_growth": stopped_no_growth,
        "sort_switched": sort_switched,
    }


def _pick_dwell_target_ms(dwell_range: list[float] | tuple[float, float]) -> float:
    lo = max(0.0, float(dwell_range[0]))
    hi = max(lo, float(dwell_range[1]))
    return random.uniform(lo, hi) if hi > lo else lo


def fetch_reel(
    target: dict[str, Any],
    *,
    session_factory: Callable[[], AsideMcpSession] = AsideMcpSession,
    stage_log: list[dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    js_budget_ms: int = JS_BUDGET_MS,
    chunk_budget_ms: int = CHUNK_BUDGET_MS,
    panel_wait_ms: int = PANEL_WAIT_MS,
    pace_more_ms: tuple[int, int] = (500, 1200),
    pace_reply_ms: tuple[int, int] = (300, 700),
    chunk_max_bytes: int = EXTRACT_CHUNK_MAX_BYTES,
    more_poll_ms: int = MORE_POLL_INTERVAL_MS,
    more_idle_polls: int = MORE_IDLE_POLLS,
    more_busy_extra_polls: int = MORE_BUSY_EXTRA_POLLS,
) -> dict[str, Any]:
    """릴스 1건의 본문·댓글을 단일 `aside mcp` 세션·단일 탭으로 분할 수집한다."""
    url = target["url"]
    limit = target.get("limit")
    dwell_range = target.get("dwell_ms") or [20_000.0, 40_000.0]
    dwell_target_ms = _pick_dwell_target_ms(dwell_range)

    session = session_factory()
    call_index = 0
    captured_so_far = 0
    done_reason: str | None = None
    opened_at: float | None = None
    last_comments: list[dict[str, Any]] | None = None
    last_meta: dict[str, Any] | None = None
    last_state: str | None = None
    sort_switched = False
    more_clicks = 0
    stopped_no_growth = False
    panel_present = False
    post_result: dict[str, Any] | None = None
    raised_exc: BaseException | None = None
    cleanup_info: dict[str, Any] | None = None

    def record_stage(stage: str, elapsed_ms: int, **extra: Any) -> None:
        _emit_stage(
            {
                "stage": stage,
                "elapsed_ms": int(elapsed_ms),
                "call_index": call_index,
                "captured_so_far": captured_so_far,
                "done_reason": done_reason,
                **extra,
            },
            stage_log,
        )

    def apply_extract(step_data: dict[str, Any], first_raw_out: str) -> tuple[bool, str | None]:
        nonlocal last_comments, last_meta, last_state, captured_so_far
        nonlocal sort_switched, more_clicks, stopped_no_growth, panel_present, call_index
        if "sort_switched" in step_data:
            sort_switched = bool(step_data["sort_switched"])
        if "more_clicks" in step_data:
            more_clicks = int(step_data["more_clicks"] or 0)
        if "stopped_no_growth" in step_data:
            stopped_no_growth = bool(step_data["stopped_no_growth"])
        if "panel_present" in step_data:
            panel_present = bool(step_data["panel_present"])
        ext = step_data.get("extract")
        if not isinstance(ext, dict) or not ext.get("panel"):
            return True, None
        base_meta = ext.get("comments_meta") or {}
        if ext.get("chunked") is True and isinstance(ext.get("chunk"), dict):
            total_expected = int(ext.get("total_comments") or 0)
            assembled: list[dict[str, Any]] = []
            part_buf: list[str] = []
            chunk_count = 0
            raw_line = next((l for l in (first_raw_out or "").splitlines() if l.startswith(PREFIX)), "")
            max_chunk_chars = len(raw_line)
            max_chunk_bytes = len(raw_line.encode("utf-8"))
            chunk_err: str | None = None
            cur_chunk: dict[str, Any] = ext["chunk"]
            t_chunks = time.monotonic()

            def consume_chunk(ch: dict[str, Any]) -> tuple[bool, int, int]:
                mode = ch.get("mode")
                if mode == "items" and isinstance(ch.get("items"), list):
                    if part_buf:
                        return False, -1, -1
                    assembled.extend(ch["items"])
                    return True, int(ch.get("next_offset") or 0), int(ch.get("next_part_offset", -1))
                if mode == "item_parts" and isinstance(ch.get("part"), str):
                    part_buf.append(ch["part"])
                    next_part = int(ch.get("next_part_offset", -1))
                    next_off = int(ch.get("next_offset") or 0)
                    if next_part < 0:
                        item_obj = json.loads("".join(part_buf))
                        part_buf.clear()
                        if not isinstance(item_obj, dict):
                            return False, -1, -1
                        assembled.append(item_obj)
                    return True, next_off, next_part
                return False, -1, -1

            prev_off = -1
            prev_part = -1
            while True:
                chunk_count += 1
                try:
                    ok, next_off, next_part = consume_chunk(cur_chunk)
                except ValueError as exc:
                    chunk_err = "parse_error"
                    record_stage(
                        "extractChunks",
                        round((time.monotonic() - t_chunks) * 1000),
                        chunk_count=chunk_count,
                        max_chunk_chars=max_chunk_chars,
                        max_chunk_bytes=max_chunk_bytes,
                        total_comments_in_snapshot=total_expected,
                        chunk_complete=False,
                        error_kind="parse_error",
                        json_error_type=type(exc).__name__,
                    )
                    break
                if not ok:
                    chunk_err = "parse_error"
                    record_stage(
                        "extractChunks",
                        round((time.monotonic() - t_chunks) * 1000),
                        chunk_count=chunk_count,
                        max_chunk_chars=max_chunk_chars,
                        max_chunk_bytes=max_chunk_bytes,
                        total_comments_in_snapshot=total_expected,
                        chunk_complete=False,
                        error_kind="parse_error",
                    )
                    break
                if cur_chunk.get("complete") is True and not part_buf:
                    record_stage(
                        "extractChunks",
                        round((time.monotonic() - t_chunks) * 1000),
                        chunk_count=chunk_count,
                        max_chunk_chars=max_chunk_chars,
                        max_chunk_bytes=max_chunk_bytes,
                        total_comments_in_snapshot=total_expected,
                        chunk_complete=True,
                    )
                    break
                if (next_off, next_part) == (prev_off, prev_part):
                    chunk_err = "parse_error"
                    record_stage(
                        "extractChunks",
                        round((time.monotonic() - t_chunks) * 1000),
                        chunk_count=chunk_count,
                        max_chunk_chars=max_chunk_chars,
                        max_chunk_bytes=max_chunk_bytes,
                        total_comments_in_snapshot=total_expected,
                        chunk_complete=False,
                        error_kind="no_chunk_progress",
                    )
                    break
                prev_off, prev_part = next_off, next_part
                call_index += 1
                try:
                    ch_out = session.repl(
                        _build_extract_chunk_script(
                            next_off,
                            part_offset=next_part,
                            chunk_max_bytes=chunk_max_bytes,
                        )
                    )
                    ch_line = next((l for l in (ch_out or "").splitlines() if l.startswith(PREFIX)), "")
                    max_chunk_chars = max(max_chunk_chars, len(ch_line))
                    max_chunk_bytes = max(max_chunk_bytes, len(ch_line.encode("utf-8")))
                    ch_payload = _extract_mcp_json(ch_out)
                except _McpParseError as exc:
                    chunk_err = exc.kind
                    record_stage(
                        "extractChunks",
                        round((time.monotonic() - t_chunks) * 1000),
                        chunk_count=chunk_count + 1,
                        max_chunk_chars=max_chunk_chars,
                        max_chunk_bytes=max_chunk_bytes,
                        total_comments_in_snapshot=total_expected,
                        chunk_complete=False,
                        error_kind=exc.kind,
                        **exc.diag,
                    )
                    break
                except _ig_shared.InstagramAsideError as exc:
                    chunk_err = exc.kind
                    record_stage(
                        "extractChunks",
                        round((time.monotonic() - t_chunks) * 1000),
                        chunk_count=chunk_count + 1,
                        max_chunk_chars=max_chunk_chars,
                        max_chunk_bytes=max_chunk_bytes,
                        total_comments_in_snapshot=total_expected,
                        chunk_complete=False,
                        error_kind=exc.kind,
                    )
                    break
                if ch_payload.get("status") != "ok" or not isinstance(ch_payload.get("chunk"), dict):
                    chunk_err = str(ch_payload.get("status") or "execution_failed")
                    record_stage(
                        "extractChunks",
                        round((time.monotonic() - t_chunks) * 1000),
                        chunk_count=chunk_count + 1,
                        max_chunk_chars=max_chunk_chars,
                        max_chunk_bytes=max_chunk_bytes,
                        total_comments_in_snapshot=total_expected,
                        chunk_complete=False,
                        error_kind=chunk_err,
                    )
                    break
                cur_chunk = ch_payload["chunk"]

            if chunk_err is None:
                last_comments = assembled
                last_state = ext.get("comments_state")
                last_meta = {
                    **base_meta,
                    "panel_present": True,
                    "more_clicks": more_clicks,
                    "stopped_no_growth": stopped_no_growth,
                    "sort_switched": sort_switched,
                }
                captured_so_far = len(last_comments)
                return True, None

            # 부분 묶음 실패 시 더 많은 완전 댓글 스냅샷을 유지하고 미완료(partial)로 남긴다.
            # JS extract는 전체 스냅샷 기준으로 집계하므로 수신된 assembled 목록으로 다시 센다.
            if len(assembled) > len(last_comments or []):
                last_comments = assembled
                top_level_count = sum(
                    1 for c in assembled if isinstance(c, dict) and not c.get("is_reply")
                )
                expanded_reply_count = sum(
                    1 for c in assembled if isinstance(c, dict) and bool(c.get("is_reply"))
                )
                last_meta = {
                    **base_meta,
                    "panel_present": True,
                    "top_level_count": top_level_count,
                    "expanded_reply_count": expanded_reply_count,
                    # DOM 전체에서만 알 수 있는 미펼침 답글 수는 부분 수신본과 대조 불가하므로 미확정(None)으로 둔다.
                    "collapsed_reply_threads": None,
                    "more_clicks": more_clicks,
                    "stopped_no_growth": stopped_no_growth,
                    "sort_switched": sort_switched,
                }
            elif last_meta is not None:
                last_meta = {
                    **last_meta,
                    "more_clicks": more_clicks,
                    "stopped_no_growth": stopped_no_growth,
                    "sort_switched": sort_switched,
                }
            if last_comments:
                last_state = "partial"
                captured_so_far = len(last_comments)
            return False, f"call_chunk_{chunk_err}"

        if isinstance(ext.get("comments"), list):
            last_comments = ext["comments"]
            last_state = ext.get("comments_state")
            last_meta = {
                **base_meta,
                "panel_present": True,
                "more_clicks": more_clicks,
                "stopped_no_growth": stopped_no_growth,
                "sort_switched": sort_switched,
            }
            captured_so_far = len(last_comments)
        return True, None

    try:
        init_ms = session.start()
        record_stage("mcpInit", init_ms)

        # Call 1: bootstrap + openTab + gate + readPost
        call_index = 1
        session.tab_open_unknown = True
        open_out = session.repl(_build_bootstrap_and_open_script(url, js_budget_ms=js_budget_ms))
        open_payload = _extract_mcp_json(open_out)
        if open_payload.get("tab_opened") is True:
            session.tab_opened = True
            session.tab_open_unknown = False
        elif not open_payload.get("cleanup_failed"):
            session.tab_open_unknown = False
        for st in open_payload.get("stages") or []:
            if isinstance(st, dict) and "stage" in st:
                extra = {k: v for k, v in st.items() if k not in {"stage", "elapsed_ms"}}
                record_stage(st["stage"], int(st.get("elapsed_ms") or 0), **extra)
        status = open_payload.get("status")
        if status != "ok":
            done_reason = str(status or "data_unavailable")
            raise _ig_shared.InstagramAsideError(
                done_reason,
                cleanup_failed=bool(open_payload.get("cleanup_failed")),
            )

        opened_at = time.monotonic()
        post_result = open_payload["post"]
        is_reel = bool(open_payload.get("is_reel"))

        if is_reel and target.get("comments"):
            phase = "open"
            while phase != "done":
                call_index += 1
                step_script = _build_reel_step_script(
                    phase,
                    limit=limit,
                    js_budget_ms=js_budget_ms,
                    chunk_budget_ms=chunk_budget_ms,
                    panel_wait_ms=panel_wait_ms,
                    pace_more_ms=pace_more_ms,
                    pace_reply_ms=pace_reply_ms,
                    chunk_max_bytes=chunk_max_bytes,
                    more_poll_ms=more_poll_ms,
                    more_idle_polls=more_idle_polls,
                    more_busy_extra_polls=more_busy_extra_polls,
                )
                try:
                    step_out = session.repl(step_script)
                    step_payload = _extract_mcp_json(step_out)
                except _McpParseError as exc:
                    done_reason = f"call_{exc.kind}"
                    record_stage("extract", 0, error_kind=exc.kind, **exc.diag)
                    break
                except _ig_shared.InstagramAsideError as exc:
                    if exc.kind in _STOP_KINDS:
                        done_reason = exc.kind
                        raise
                    done_reason = f"call_{exc.kind}"
                    record_stage("extract", 0, error_kind=exc.kind)
                    break

                step_status = step_payload.get("status")
                if step_status != "ok":
                    for st in step_payload.get("stages") or []:
                        if isinstance(st, dict) and "stage" in st:
                            extra = {k: v for k, v in st.items() if k not in {"stage", "elapsed_ms"}}
                            record_stage(st["stage"], int(st.get("elapsed_ms") or 0), **extra)
                    if step_status in _STOP_KINDS:
                        done_reason = str(step_status)
                        raise _ig_shared.InstagramAsideError(done_reason)
                    done_reason = f"call_{step_status or 'execution_failed'}"
                    break

                prev_captured = captured_so_far
                prev_expanded = int((last_meta or {}).get("expanded_reply_count") or 0)
                prev_shown = (last_meta or {}).get("panel_shown_count")
                chunk_ok, chunk_err_reason = apply_extract(step_payload, step_out)
                if not chunk_ok:
                    done_reason = chunk_err_reason or "call_chunk_parse_error"
                    break
                if step_payload.get("done_reason"):
                    done_reason = str(step_payload["done_reason"])
                for st in step_payload.get("stages") or []:
                    if isinstance(st, dict) and "stage" in st:
                        extra = {k: v for k, v in st.items() if k not in {"stage", "elapsed_ms"}}
                        record_stage(st["stage"], int(st.get("elapsed_ms") or 0), **extra)

                next_phase = step_payload.get("phase")
                if phase == "more" and next_phase == "more":
                    more_clicks_in_call = sum(
                        int(st.get("clicks") or 0)
                        for st in (step_payload.get("stages") or [])
                        if isinstance(st, dict) and st.get("stage") == "clickMore"
                    )
                    new_shown = (last_meta or {}).get("panel_shown_count")
                    shown_grew = prev_shown is not None and new_shown is not None and new_shown > prev_shown
                    if more_clicks_in_call > 0 and captured_so_far <= prev_captured and not shown_grew:
                        stopped_no_growth = True
                        if last_meta is not None:
                            last_meta["stopped_no_growth"] = True
                        if last_comments:
                            last_state = "partial"
                        done_reason = "stopped_no_growth"
                        phase = "done"
                        continue
                if phase == "reply" and next_phase == "reply":
                    reply_clicks = sum(
                        int(st.get("clicks") or 0)
                        for st in (step_payload.get("stages") or [])
                        if isinstance(st, dict) and st.get("stage") == "clickReply"
                    )
                    new_expanded = int((last_meta or {}).get("expanded_reply_count") or 0)
                    if reply_clicks > 0 and captured_so_far <= prev_captured and new_expanded <= prev_expanded:
                        stopped_no_growth = True
                        if last_meta is not None:
                            last_meta["stopped_no_growth"] = True
                        if last_comments:
                            last_state = "partial"
                        done_reason = "stopped_no_growth"
                        phase = "done"
                        continue
                if next_phase in {"more", "reply", "done"}:
                    phase = next_phase
                else:
                    done_reason = done_reason or "execution_failed"
                    break

            if done_reason is None:
                done_reason = "exhausted"

            if last_comments is not None and last_meta is not None:
                final_state = last_state or ("partial" if last_comments else "unavailable")
                if last_comments and done_reason.startswith("call_"):
                    final_state = "partial"
                post_result = {
                    **post_result,
                    "comments_state": final_state,
                    "reel_comments": last_comments,
                    "comments_meta": last_meta,
                }
            elif done_reason == "panel_missing":
                # 패널 자체가 없는 경우 기존 postResult(comments_state) 유지
                pass
            elif done_reason == "navigated_away":
                pass
            else:
                post_result = {
                    **post_result,
                    "comments_state": "unavailable",
                    "reel_comments": [],
                    "comments_meta": _empty_unavailable_meta(
                        panel_present=panel_present,
                        more_clicks=more_clicks,
                        stopped_no_growth=stopped_no_growth,
                        sort_switched=sort_switched,
                    ),
                }
        else:
            done_reason = "not_reel"

        # post_dwell_seconds는 댓글 읽는 시간에 포함해 계산하고 남은 시간만 채운다.
        elapsed_on_page_ms = (time.monotonic() - opened_at) * 1000.0
        remaining_ms = max(0.0, dwell_target_ms - elapsed_on_page_ms)
        if remaining_ms > 0:
            sleep_fn(remaining_ms / 1000.0)
        total_dwell_ms = round((time.monotonic() - opened_at) * 1000.0)
        post_result["dwell_ms"] = [total_dwell_ms]
        record_stage(
            "dwell",
            total_dwell_ms,
            dwell_ms=total_dwell_ms,
            dwell_target_ms=round(dwell_target_ms),
            dwell_extra_ms=round(remaining_ms),
        )
        return post_result
    except BaseException as exc:
        raised_exc = exc
        raise
    finally:
        cleanup_info = session.close()
        record_stage(
            "closeTab",
            int(cleanup_info.get("close_ms") or 0),
            tab_closed=bool(cleanup_info.get("tab_closed")),
            mcp_pid_alive=bool(cleanup_info.get("pid_alive")),
        )
        if raised_exc is None and not cleanup_info.get("tab_closed") and post_result is not None:
            post_result["cleanup_failed"] = True
        elif isinstance(raised_exc, _ig_shared.InstagramAsideError):
            new_cf = not bool(cleanup_info.get("tab_closed"))
            if raised_exc.cleanup_failed != new_cf:
                raised_exc.cleanup_failed = new_cf
                raised_exc.args = _ig_shared.InstagramAsideError(
                    raised_exc.kind,
                    cleanup_failed=new_cf,
                    status_code=raised_exc.status_code,
                    retry_at=raised_exc.retry_at,
                    wait_seconds=raised_exc.wait_seconds,
                ).args
