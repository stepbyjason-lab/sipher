r"""
sipher-fb 포스트 수집 — 자작 수집 도구 fb_scrape_playwright 골격 이식.

변경점(설계 docs/00-overview §4·§8):
- 하드코딩 개인 아카이브 경로 제거 → media_dir 인자화.
- 인물 특정 프로필 하드코딩 → 임의 FB 프로필/페이지 URL 입력.
- 내부 도구 posts_pw.jsonl 포맷 → 중간 post dict 리스트(T5 __init__.normalize가 정규화).
- 인증은 호출 측이 auth.authenticated_context로 연 BrowserContext를 주입(이 모듈은 세션 미관리).

핵심 알고리즘 보존(자작 수집 도구에서 이식):
- scroll + `div[role='article']` evaluate로 permalink·본문·이미지·영상 URL 수집.
- 발견 즉시 인증 `context.request.get`으로 다운로드 — FB CDN URL은 1~2h 내 만료된다.
- 영상 URL은 기록만(T4 refetch_video가 별도 다운로드). 풀사이즈 보강은 T3 refetch_images.

견고성/보안 가드(멀티렌즈 수렴 — Naver scrape.py 참조 구현의 9개 패턴):
1. 입력 검증: 프로필/페이지 ID 정규식 + 길이상한, 입력 URL은 facebook.com 호스트만(임의 goto 차단).
2. _redact(url): 모든 로그에서 쿼리(서명 oh/oe) 제거 — 불변식 2.
3. 다운로드 크기 상한(content-length 사전 + body 사후 2중) — 메모리/디스크 고갈 차단.
4. 원자적 쓰기(tmp→replace) + 실패 시 tmp 정리 — 부분 파일 방지. 재실행 안전(해시 파일 skip).
5. 다운로드/이미지 호스트 화이트리스트(SSRF) — fbcdn.net 계열만.
6. 에러 로그 레벨: 운영이슈(디스크/네트워크)=warning, 흔한 실패(4xx/과소)=debug, 예외=type만+exc_info(debug).
7. 포스트별 try/except(한 포스트 실패가 전체 중단 안 함) + 정중 지연(scroll 사이).
8. evaluate JS는 DOM 기반(정규식 파싱 최소) — likes/comments만 fail-fast 정규식 + html.unescape.
9. 정직 라벨: article DOM 이미지는 썸네일급 → image_label="article_cdn"(풀사이즈 회수는 T3). 허위 '원본' 금지.
"""
from __future__ import annotations

import hashlib
import html
import logging
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

from . import auth

if TYPE_CHECKING:
    from playwright.sync_api import APIRequestContext, BrowserContext, Page

_log = logging.getLogger(__name__)

# 입력 검증 (URL 경로 주입 / 임의 호스트 goto 차단). 길이 상한으로 로그폭탄/과장 입력 방지.
# FB username: 영문/숫자/'.' (페이지·프로필), 레거시 profile.php는 URL 형태로만 허용.
_VALID_PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.]{0,63}")
_ALLOWED_TARGET_HOST = re.compile(r"^https?://(?:[\w-]+\.)*facebook\.com/", re.I)
_EXT_RE = re.compile(r"\.(jpg|jpeg|png|gif|webp)", re.I)

# CDN 호스트 화이트리스트 (SSRF 차단). 이미지=fbcdn 계열만, 영상도 동일 계열.
_ALLOWED_CDN_HOST = re.compile(r"^https?://(?:[\w-]+\.)*fbcdn\.net/", re.I)

# 좋아요/댓글 수 — fail-fast 정규식(ReDoS 회피: 숫자 그룹 직결)
_LIKES_RE = re.compile(r"(?:좋아요|Likes?)[^\d]{0,8}(\d[\d,]*)")
_COMMENTS_RE = re.compile(r"(?:댓글|Comments?)[^\d]{0,8}(\d[\d,]*)")

# 응답 크기 상한 (자원 고갈 차단)
_MAX_IMG = 50 << 20  # 50 MB (FB 사진 단건 상한 — 넉넉)

# 댓글 본문 후행 메타(시간·좋아요·답글달기·원본보기·좋아요수) 분리용 — fail-fast 라인 매칭
# (de-risk spike 05_extract_comments_final.py 실측: "...메시지\n15시간\n좋아요\n답글 달기\n
#  원본 보기(영어)\n9" 패턴, ko-KR locale 기준. en-US UI 대비 영문 상대시간도 포함 —
#  계약 Task-lens: "다국어(한국어/영어 UI) 양쪽에서 동작하는가"). 시간 표기(N시간/N분/N일/
#  N초/어제/방금, N hour(s)/N min(ute)(s)/N day(s)/N sec(ond)(s)/yesterday/just now)·
# 순수 숫자(좋아요수)·고정 UI 문구를 후행에서부터 제거한다.
_COMMENT_META_LINE_RE = re.compile(
    r"^(?:\d+\s*(?:초|분|시간|일|주|개월|년)|어제|방금|"
    r"\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|week|weeks)\b|"
    r"yesterday|just\s+now|"
    r"좋아요|Like|답글\s*달기|Reply|원본\s*보기\([^)]{0,20}\)|See\s+translation|"
    r"\d[\d,]{0,9})$", re.I)
# "답글 N개"/"답글 더 보기" 확장 버튼 텍스트(ko-KR + en-US 양쪽, 토글 후 "숨기기"/"Hide" 및 "답글 달기" 제외)
_REPLY_EXPAND_RE = re.compile(
    r"^(?![\s\S]*(?:숨기|\bhide\b|답글\s*달기))[\s\S]*"
    r"(?:답글\s*[\d,]+\s*개|답글\s*(?:모두\s*)?더\s*보기|이전\s*답글\s*(?:더\s*)?보기|"
    r"[\d,]+\s*repl(?:y|ies)|(?:view|see)\s+(?:all\s+|more\s+|previous\s+)?replies)",
    re.I,
)
_MORE_COMMENTS_RE = re.compile(
    r"^(?:댓글\s*(?:[\d,]+\s*개\s*)?더\s*보기|이전\s*댓글\s*(?:더\s*)?보기|"
    r"(?:View|See)\s+(?:more|previous)\s+comments(?:\s*\([\d,]+\))?)$",
    re.I,
)
_SORT_RELEVANT_RE = re.compile(r"^(?:관련성\s*높은\s*댓글|Most\s+relevant)$", re.I)
_SORT_ALL_LINE_RE = re.compile(r"^(?:모든\s*댓글|All\s+comments)$", re.I)

# R01-H4: 릴스 댓글 패널([role="complementary"]) 판별·파싱 정규식
_REEL_URL_PATH_RE = re.compile(r"^/reels?/[0-9]+/?$")
_REEL_COMMENT_ARIA_KO_RE = re.compile(
    r"^(?P<time>.+?)\s*전에\s+(?P<author>.+?)님이\s*남긴\s*댓글$"
)
_REEL_REPLY_ARIA_KO_RE = re.compile(
    r"^(?P<time>.+?)\s*전에\s+(?P<parent_author>.+?)님의\s*댓글에\s+(?P<author>.+?)님이\s*남긴\s*답글$"
)
_REEL_COMMENT_ARIA_EN_RE = re.compile(
    r"^Comment by\s+(?P<author>.+?)\s+(?P<time>.+?)\s+ago$", re.I
)
_REEL_REPLY_ARIA_EN_RE = re.compile(
    r"^Reply by\s+(?P<author>.+?)\s+to\s+(?P<parent_author>.+?)'s comment\s+(?P<time>.+?)\s+ago$",
    re.I,
)
_COUNTER_KO_RE = re.compile(r"(\d[\d,]*)\s*개\s*중\s*(\d[\d,]*)\s*개")
_COUNTER_EN_RE = re.compile(r"(\d[\d,]*)\s+of\s+(\d[\d,]*)", re.I)
_COLLAPSED_REPLY_COUNT_RE = re.compile(r"답글\s*(\d[\d,]*)\s*개|(\d[\d,]*)\s*repl(?:y|ies)", re.I)
_COMMENT_BTN_COUNT_RE = re.compile(
    r"(?:댓글\s*(\d[\d,]*)\s*개|(\d[\d,]*)\s*comments?)", re.I
)
_COMMENT_OPEN_BTN_EXCLUDE_RE = re.compile(
    r"(?:남기기|달기|추가|첨부|스티커|GIF|전환|숨기|신고|정렬|설정|필터|작성|입력|삭제|수정|좋아요|"
    r"write|add|attach|sticker|switch|hide|report|sort|filter|setting|option|edit|delete|like)",
    re.I,
)

_EXPAND_CLICK_TIMEOUT_MS = 4000
_EXPAND_SETTLE_MS = 900
_POLL_STEP_MS = 120
_POLL_MAX_STEPS = 15

class FacebookBlockError(RuntimeError):
    """실제 보안 확인(캡차)·계정 경고(체크포인트)·일시 차단 화면 감지 시 즉시 중단 예외."""

    _MESSAGES = {
        "captcha": "Facebook 보안 확인(캡차) 화면이 감지되어 즉시 중단했습니다. 같은 계정의 재시도를 멈추고 브라우저에서 직접 확인하세요.",
        "account_warning": "Facebook 계정 경고·본인 확인(체크포인트) 화면이 감지되어 즉시 중단했습니다. 같은 계정의 재시도를 멈추고 브라우저에서 직접 확인하세요.",
        "access_restricted": "Facebook 일시 차단·이용 제한 화면이 감지되어 즉시 중단했습니다. 같은 계정의 재시도를 멈추고 잠시 뒤 다시 확인하세요.",
    }

    def __init__(self, kind: str):
        self.kind = kind
        msg = self._MESSAGES.get(kind, "Facebook 경고·확인 화면이 감지되어 즉시 중단했습니다.")
        super().__init__(f"{msg} [{kind}]")


_DETECT_LOGIN_WALL_JS = r"""(bodyHint) => {
    try {
        const here = new URL(location.href);
        if (/^\/(login|recover)(\/|\.php|$)/i.test(here.pathname)) return "auth_required";
        if (/^\/(checkpoint|two_step_verification|two_factor)(\/|\.php|$)/i.test(here.pathname)) return "account_warning";
    } catch (_) {}
    const visible = el => {
        if (!el || !el.getClientRects || el.getClientRects().length === 0) return false;
        const st = window.getComputedStyle ? window.getComputedStyle(el) : null;
        return !st || (st.visibility !== "hidden" && st.display !== "none");
    };
    const all = (sel, root = document) => Array.from(root.querySelectorAll(sel));
    if (all("iframe").some(f => visible(f) && /captcha|challenge|turnstile|arkose|recaptcha|hcaptcha/i.test(f.src || ""))) {
        return "captcha";
    }
    if (all('input[type="password"], input[name="pass"], form[action*="/login"] input').some(visible)) {
        return "auth_required";
    }
    const loginBtnRe = /^(?:Facebook에\s*로그인|Log\s+in\s+to\s+Facebook)$/i;
    if (all('[role="button"], button, a[role="button"]').some(btn => {
        if (!visible(btn)) return false;
        const aria = (btn.getAttribute("aria-label") || "").trim();
        const txt = (btn.innerText || "").replace(/\s+/g, " ").trim();
        return loginBtnRe.test(aria) || loginBtnRe.test(txt);
    })) {
        return "auth_required";
    }
    const classifySignal = text => {
        if (/captcha|보안\s*문자|보안\s*확인|confirm (?:that )?you(?:'|’)re human|로봇이\s*아님/i.test(text)) return "captcha";
        if (/계정.{0,20}(?:잠겼|잠겨|정지|경고|제한)|비정상적인\s*활동|본인\s*확인|account.{0,30}(?:locked|suspended|restricted)|confirm your identity|unusual activity/i.test(text)) return "account_warning";
        if (/일시적으로\s*차단|기능을\s*사용할\s*수\s*없|너무\s*빨리|temporarily blocked|can(?:'|’)t use this feature|going too fast/i.test(text)) return "access_restricted";
        if (/Facebook에서 더 많은 콘텐츠 보기|Facebook에 로그인|로그인해야|로그인하여|계속하려면 로그인|See more on Facebook|Log in to (?:Facebook|continue)|You must log in/i.test(text)) return "auth_required";
        return "";
    };
    const snippet = (bodyHint || "").trim().split("\n")[0].slice(0, 30);
    for (const box of all('[role="alertdialog"], [role="dialog"]')) {
        if (!visible(box)) continue;
        if (box.querySelector && box.querySelector('[role="article"]')) continue;
        const text = (box.innerText || "").trim();
        if (!text || text.length > 1500 || (snippet && text.includes(snippet))) continue;
        const kind = classifySignal(text);
        if (kind) return kind;
    }
    if (!document.querySelector('[role="article"], [role="complementary"], [role="main"] video, [role="main"] h2 a[href], [role="main"] h3 a[href]')) {
        const sample = ((document.body && document.body.innerText) || "").slice(0, 4000);
        const kind = classifySignal(sample);
        if (kind) return kind;
    }
    return "";
}"""

# article DOM에서 permalink·본문·이미지·영상을 한 번에 추출하는 평가 스크립트.
# (자작 수집 도구 evaluate 이식 — fbcdn 이미지 + width 필터, video src/source)
_COLLECT_JS = r"""() => {
    const out = [];
    const articles = document.querySelectorAll("div[role='article']");
    articles.forEach(a => {
        let permalink = null;
        a.querySelectorAll("a[href*='/posts/'], a[href*='/videos/'], a[href*='story_fbid=']").forEach(x => {
            if (!permalink && x.href) permalink = x.href;
        });
        const imgs = [];
        a.querySelectorAll("img").forEach(img => {
            if (img.src && img.src.includes("fbcdn") && img.width > 100) imgs.push(img.src);
        });
        const vids = [];
        a.querySelectorAll("video").forEach(v => {
            if (v.src) vids.push(v.src);
            v.querySelectorAll("source").forEach(s => { if (s.src) vids.push(s.src); });
        });
        const text = a.innerText ? a.innerText.slice(0, 2000) : "";
        out.push({permalink, images: imgs, videos: vids, text});
    });
    return out;
}"""

# 댓글 후보 article 수집 — de-risk spike(05_extract_comments_final.py) 실측 로직 이식.
# 본문 article(캡션 텍스트로 식별)을 기준점으로 **그 뒤에 오는** div[role='article']만
# 댓글 후보로 순회한다(§③: role=article이 본문·댓글 양쪽에 재사용되고, 뉴스피드 무관
# 포스트가 섞여 들어오므로 순수 인덱스 기반 구분은 오탐 위험 — 캡션 텍스트 매칭으로
# 본문 위치를 먼저 고정한 뒤 "그 이후"만 스캔).
# skeleton("읽어들이는 중...")은 텍스트/aria-label로 걸러 빈 댓글 항목이 안 섞이게 한다.
# 반환은 원시 텍스트(author_guess 포함 raw innerText)만 — 후행 메타 분리는 Python
# 쪽(_parse_comment_text)에서 pytest 가능하게 분리한다(계약 §검증계획 2).
# 일반 글 댓글 수집 전 단계(정렬 전환·더 보기·답글 확장·최종 추출)가 공유하는 단일 포커스 article 해석기.
# 첫 호출에서 확정한 외곽 포스트 article에 data-sipher-focus-article="1"을 표시해 정렬 전환 등으로
# 내부 버튼/댓글 텍스트가 바뀐 뒤에도 모든 단계가 정확히 같은 포커스 article과 후보 범위를 본다.
_RESOLVE_POST_COMMENT_SCOPE_JS = r"""
    const resolvePostScope = (captionHint) => {
        const articles = Array.from(document.querySelectorAll("div[role='article']"))
            .filter(a => !a.closest('[role="complementary"]'));
        const captionGiven = Boolean(captionHint && String(captionHint).trim());
        if (!articles.length) {
            return {articles, focusArt: null, bodyMatched: false, captionGiven, commentArticles: [], controlRoot: document};
        }
        const norm = s => (s || "").replace(/\s+/g, " ").trim();
        const purePostText = a => {
            const clone = a.cloneNode(true);
            clone.querySelectorAll('div[role="article"], [role="button"], button').forEach(n => n.remove());
            return norm(clone.innerText || clone.textContent || "");
        };
        let focusArt = document.querySelector("div[role='article'][data-sipher-focus-article='1']");
        let bodyMatched = focusArt ? focusArt.getAttribute("data-sipher-focus-matched") === "1" : false;

        if (!focusArt) {
            const outer = articles.filter(a => !(a.parentElement && a.parentElement.closest("div[role='article']")));
            const dlgOuter = outer.filter(a => Boolean(a.closest('[role="dialog"]')));
            const pool = dlgOuter.length ? dlgOuter : (outer.length ? outer : articles);
            if (captionGiven) {
                const nHint = norm(captionHint);
                const sortRe = /관련성\s*높은\s*댓글|모든\s*댓글|Most\s+relevant|All\s+comments/i;
                const prefix = sortRe.test(String(captionHint)) ? norm(String(captionHint).split(sortRe)[0]) : "";
                const hit = pool.find(a => norm(a.innerText || "").includes(nHint) || purePostText(a).includes(nHint))
                    || (prefix ? (pool.find(a => purePostText(a) === prefix) || (prefix.length >= 12 ? pool.find(a => norm(a.innerText || "").includes(prefix)) : null)) : null);
                if (hit) { focusArt = hit; bodyMatched = true; }
            } else {
                let best = pool[0];
                let bestLen = -1;
                for (const a of pool) {
                    const len = purePostText(a).length;
                    if (len > bestLen) { bestLen = len; best = a; }
                }
                focusArt = best;
                bodyMatched = true;
            }
            if (focusArt) {
                focusArt.setAttribute("data-sipher-focus-article", "1");
                focusArt.setAttribute("data-sipher-focus-matched", bodyMatched ? "1" : "0");
            }
        }

        let commentArticles = [];
        let controlRoot = document;
        if (focusArt) {
            const nested = Array.from(focusArt.querySelectorAll("div[role='article']"));
            const dlg = focusArt.closest('[role="dialog"]');
            if (nested.length > 0) {
                commentArticles = nested;
                controlRoot = dlg || focusArt;
            } else if (dlg) {
                const dlgArts = Array.from(dlg.querySelectorAll("div[role='article']"));
                const idx = dlgArts.indexOf(focusArt);
                commentArticles = idx >= 0 ? dlgArts.slice(idx + 1) : [];
                controlRoot = dlg;
            } else {
                const idx = articles.indexOf(focusArt);
                commentArticles = idx >= 0 ? articles.slice(idx + 1) : [];
                controlRoot = document;
            }
        } else {
            // caption이 주어졌으나 어떤 article과도 매칭되지 않은 저신뢰 상태:
            // 클릭 단계는 focusArt === null을 보고 타 포스트 버튼 오클릭을 차단하고,
            // 추출 단계만 기존 round-16 idx0 폴백(partial 라벨)을 유지한다.
            commentArticles = articles.slice(1);
            controlRoot = null;
        }
        const allowControlBtn = btn => {
            if (btn.closest('a[href]') || btn.querySelector('a[href]')) return false;
            if (!controlRoot || !controlRoot.contains(btn)) return false;
            const art = btn.closest("div[role='article']");
            if (art && art !== focusArt) return false;
            return Boolean(btn.getClientRects && btn.getClientRects().length > 0);
        };
        return {articles, focusArt, bodyMatched, captionGiven, commentArticles, controlRoot, allowControlBtn};
    };
"""

_COLLECT_COMMENTS_JS = (
    "(captionSnippet) => {"
    + _RESOLVE_POST_COMMENT_SCOPE_JS
    + r"""
    const scope = resolvePostScope(captionSnippet);
    const out = [];
    scope.commentArticles.forEach((a, i) => {
        const ariaLabel = a.getAttribute("aria-label") || "";
        const status = a.getAttribute("role") === "status";
        const text = a.innerText || "";
        if (status || /읽어들이는\s*중|loading/i.test(ariaLabel) || /읽어들이는\s*중|loading/i.test(text)) {
            return;  // 로딩 skeleton — skip
        }
        if (!text.trim()) return;

        let profileHref = null;
        const link = a.querySelector("a[role='link'][href]");
        if (link && link.href) profileHref = link.href;

        out.push({raw_text: text.slice(0, 4000), profile_href: profileHref, index: i});
    });
    const replyBtnRe = /^(?![\s\S]*(?:숨기|\bhide\b|답글\s*달기))[\s\S]*(?:답글\s*[\d,]+\s*개|답글\s*(?:모두\s*)?더\s*보기|이전\s*답글\s*(?:더\s*)?보기|[\d,]+\s*repl(?:y|ies)|(?:view|see)\s+(?:all\s+|more\s+|previous\s+)?replies)/i;
    const moreRe = /^(?:댓글\s*(?:[\d,]+\s*개\s*)?더\s*보기|이전\s*댓글\s*(?:더\s*)?보기|(?:View|See)\s+(?:more|previous)\s+comments(?:\s*\([\d,]+\))?)$/i;
    let hasMoreBtn = false;
    let collapsedReplyBtns = 0;
    if (scope.controlRoot) {
        scope.controlRoot.querySelectorAll('[role="button"], button').forEach(btn => {
            if (!scope.allowControlBtn(btn)) return;
            const t = (btn.innerText || "").replace(/\s+/g, " ").trim();
            if (!t) return;
            if (moreRe.test(t)) hasMoreBtn = true;
            else if (replyBtnRe.test(t)) collapsedReplyBtns += 1;
        });
    }
    // round-16: bare array → 객체. body_matched/caption_given으로 idx0 폴백 저신뢰를 신호한다.
    return {
        candidates: out,
        body_matched: scope.bodyMatched,
        caption_given: scope.captionGiven,
        has_more_button: hasMoreBtn,
        collapsed_reply_threads: collapsedReplyBtns,
    };
}"""
)

# R01-H4: 릴스 댓글 패널([role="complementary"]) 전용 수집 스크립트.
# 릴스 패널에는 본문 [role="article"]이 없고 패널 안 [role="article"] 전부가 댓글 또는
# 형제 [role="article"] 답글이다(중첩 0). 따라서 slice(bodyIdx + 1)를 쓰지 않는다.
_COLLECT_REEL_COMMENTS_JS = r"""() => {
    const findCommentButtonLabel = () => {
        const btns = Array.from(document.querySelectorAll('[role="button"], button'));
        const exclude = /남기기|달기|추가|첨부|스티커|GIF|전환|숨기|신고|정렬|설정|필터|작성|입력|삭제|수정|좋아요|write|add|attach|sticker|switch|hide|report|sort|filter|setting|option|edit|delete|like/i;
        const countRe = /(?:댓글\s*\d[\d,]*\s*개|\d[\d,]*\s*comments?)/i;
        let fallback = null;
        for (const btn of btns) {
            if (btn.closest('[role="complementary"]')) continue;
            const aria = (btn.getAttribute("aria-label") || "").trim();
            if (!aria || exclude.test(aria)) continue;
            if (!/^(?:댓글|Comments?)(?:\s|$|,)/i.test(aria)) continue;
            if (countRe.test(aria)) return aria;
            if (!fallback) fallback = aria;
        }
        return fallback;
    };

    const buttonCountLabel = findCommentButtonLabel();
    const comp = document.querySelector('div[role="complementary"]');
    if (!comp) {
        return {
            panel_present: false,
            candidates: [],
            counter_text: null,
            has_more_button: false,
            button_count_label: buttonCountLabel,
            total_collapsed_reply_threads: 0,
        };
    }

    const articles = Array.from(comp.querySelectorAll('[role="article"]'));
    const chainOf = el => {
        const c = [];
        let cur = el;
        while (cur) {
            c.push(cur);
            if (cur === comp) break;
            cur = cur.parentElement;
        }
        return c;
    };

    const replyAriaRe = /^(?:.+?\s*전에\s+.+?님의\s*댓글에\s+.+?님이\s*남긴\s*답글|Reply by\s+.+?\s+to\s+.+?'s comment\s+.+?\s+ago)$/i;
    const topArticles = articles.filter(a => !replyAriaRe.test((a.getAttribute("aria-label") || "").trim()));
    let listRoot = null;
    if (topArticles.length >= 2) {
        let common = chainOf(topArticles[0]);
        for (let i = 1; i < topArticles.length; i++) {
            const ci = new Set(chainOf(topArticles[i]));
            common = common.filter(el => ci.has(el));
        }
        if (common.length) listRoot = common[0];
    }

    const blockOf = a => {
        if (!listRoot || listRoot === a) return null;
        let cur = a;
        while (cur.parentElement && cur.parentElement !== listRoot) {
            cur = cur.parentElement;
        }
        return cur.parentElement === listRoot ? cur : null;
    };

    const replyBtnRe = /^(?![\s\S]*(?:숨기|\bhide\b|답글\s*달기))[\s\S]*(?:답글\s*[\d,]+\s*개|답글\s*(?:모두\s*)?더\s*보기|이전\s*답글\s*(?:더\s*)?보기|[\d,]+\s*repl(?:y|ies)|(?:view|see)\s+(?:all\s+|more\s+|previous\s+)?replies)/i;
    const allCollapsedLabels = [];
    comp.querySelectorAll('[role="button"], button').forEach(btn => {
        if (btn.closest('[role="article"], a[href]') || btn.querySelector('a[href]')) return;
        const t = (btn.innerText || "").replace(/\s+/g, " ").trim();
        if (t && replyBtnRe.test(t)) allCollapsedLabels.push(t);
    });
    const blocks = [];
    const blockToIdx = new Map();
    const blockReplyLabels = new Map();

    const getBlockIdx = a => {
        const blk = blockOf(a);
        if (!blk) return -1;
        if (!blockToIdx.has(blk)) {
            const idx = blocks.length;
            blocks.push(blk);
            blockToIdx.set(blk, idx);
            const labels = [];
            blk.querySelectorAll('[role="button"], button').forEach(btn => {
                if (btn.closest('[role="article"], a[href]') || btn.querySelector('a[href]')) return;
                const t = (btn.innerText || "").replace(/\s+/g, " ").trim();
                if (t && replyBtnRe.test(t)) labels.push(t);
            });
            blockReplyLabels.set(idx, labels);
        }
        return blockToIdx.get(blk);
    };

    const out = [];
    articles.forEach((a, i) => {
        const ariaLabel = (a.getAttribute("aria-label") || "").trim();
        const isStatus = a.getAttribute("role") === "status";
        const text = a.innerText || "";
        if (isStatus || /읽어들이는\s*중|loading/i.test(ariaLabel) || /읽어들이는\s*중|loading/i.test(text)) {
            return;
        }
        if (!text.trim()) return;

        const cidLinks = Array.from(a.querySelectorAll('a[href*="comment_id="]'));
        const textCidLink = cidLinks.find(l => (l.innerText || "").trim());
        const chosenLink = textCidLink || cidLinks[0] || a.querySelector("a[role='link'][href]");
        const profileHref = (chosenLink && chosenLink.href) ? chosenLink.href : null;
        const authorText = textCidLink ? (textCidLink.innerText || "").trim() : "";

        const bodyParts = Array.from(a.querySelectorAll('div[dir="auto"]'))
            .filter(d => !d.parentElement?.closest('div[dir="auto"]'))
            .map(d => (d.innerText || "").trim())
            .filter(Boolean);
        const bodyText = bodyParts.join("\n");

        const badges = Array.from(a.querySelectorAll('[role="button"]'))
            .filter(btn => /배지|badge/i.test(btn.getAttribute("aria-label") || ""))
            .map(btn => (btn.innerText || "").trim())
            .filter(Boolean);

        const blockIndex = getBlockIdx(a);
        const collapsedReplyLabels = blockIndex >= 0
            ? (blockReplyLabels.get(blockIndex) || [])
            : (topArticles.length === 1 ? allCollapsedLabels : []);

        out.push({
            index: i,
            aria_label: ariaLabel,
            raw_text: text.slice(0, 4000),
            profile_href: profileHref,
            author_text: authorText,
            body_text: bodyText,
            badges,
            block_index: blockIndex,
            collapsed_reply_labels: collapsedReplyLabels,
        });
    });

    const counterRe = /^(?:\d[\d,]*\s*개\s*중\s*\d[\d,]*\s*개|\d[\d,]*\s+of\s+\d[\d,]*)$/i;
    let counterText = null;
    for (const el of comp.querySelectorAll("span, div")) {
        if (el.children.length !== 0) continue;
        if (el.closest('[role="article"], [role="button"], button')) continue;
        const t = (el.innerText || "").trim();
        if (counterRe.test(t)) {
            counterText = t;
        }
    }

    const moreRe = /^(?:댓글\s*(?:[\d,]+\s*개\s*)?더\s*보기|이전\s*댓글\s*(?:더\s*)?보기|(?:View|See)\s+(?:more|previous)\s+comments(?:\s*\([\d,]+\))?)$/i;
    const hasMoreButton = Array.from(comp.querySelectorAll('[role="button"], button')).some(btn => {
        if (btn.closest('[role="article"], a[href]') || btn.querySelector('a[href]')) return false;
        const t = (btn.innerText || "").replace(/\s+/g, " ").trim();
        return moreRe.test(t);
    });

    return {
        panel_present: true,
        candidates: out,
        counter_text: counterText,
        has_more_button: hasMoreButton,
        button_count_label: buttonCountLabel,
        total_collapsed_reply_threads: allCollapsedLabels.length,
    };
}"""


def _decide_comments_label(*, raw_count: int, comment_count: int,
                           expand_hit_cap: bool, expand_interrupted: bool,
                           parse_fail: int, body_matched: bool,
                           caption_given: bool) -> str:
    """댓글 수집 결과 → comments_label(round-16 순수 함수, Playwright 없이 pytest 가능).

    값 집합: collected | partial | none | fetch_failed
    (login_required/not_collected은 호출측 __init__.py 책임).

    - `fetch_failed`: 후보 article은 있었으나 하나도 파싱 못함(추출 degrade — raw_count>0 & comment_count==0).
      evaluate 자체 예외도 호출측에서 이 값으로 반환한다. ('none'과 구분 = round-16 #4 목적)
    - `none`: 본문 이후 댓글 article이 0개(진짜 빈 상태 — raw_count==0).
    - `partial`: 1건 이상이나 불완전 신호 — 확장 상한/중단/일부 파싱실패, 또는 캡션이
      주어졌는데 본문 매칭 실패로 idx0 폴백(저신뢰, 뉴스피드 오탐 가능 — round-16 #5).
    - `collected`: 1건 이상 + 불완전 신호 없음 + (캡션 미지정 or 본문 매칭 성공).
    """
    if comment_count == 0:
        return "fetch_failed" if raw_count > 0 else "none"
    low_confidence_fallback = caption_given and not body_matched
    if expand_hit_cap or expand_interrupted or parse_fail or low_confidence_fallback:
        return "partial"
    return "collected"


def _redact(url: str) -> str:
    """로그용: 쿼리·프래그먼트(oh/oe 서명·토큰) 제거 — 불변식 2(서명 URL 전체를 로그에 안 남김)."""
    return url.split("?", 1)[0].split("#", 1)[0] if url else url


def _origin_key(url: str) -> tuple[str, str, int | None, str]:
    """스킴·호스트·포트·끝 슬래시를 뺀 경로 정규화 키(클릭 뒤 이탈 감지용)."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    try:
        port: int | None = parts.port
    except ValueError:
        return (scheme, parts.netloc.lower(), None, parts.path.rstrip("/"))
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    return (scheme, host, port, parts.path.rstrip("/"))


def _post_identity_key(url: str) -> tuple:
    """스킴·호스트·포트·경로 및 포스트 식별 쿼리(story_fbid·id·fbid·v) 정규화 키."""
    scheme, host, port, path = _origin_key(url)
    qs = parse_qs(urlsplit(url).query)
    ident = tuple((k, tuple(qs[k])) for k in ("story_fbid", "id", "fbid", "v") if k in qs)
    return (scheme, host, port, path, ident)


class _PostVisit:
    """단일 포스트/릴스 수집(이미지·영상·댓글) 동안 페이지 1장과 초기 영상 네트워크 캡처를 공유한다."""

    def __init__(self, *, capture_video: bool = False, video_filter=None):
        self.capture_video = capture_video
        self._video_filter = video_filter
        self.page: Page | None = None
        self.final_url: str | None = None
        self.identity_key: tuple | None = None
        self.initial_dialog_count: int = 0
        self.collapsed_snippet: str | None = None
        self.captured_videos: list[str] = []
        self._listener = None

    def attach_video_capture(self, page: Page) -> None:
        if not self.capture_video or self._video_filter is None or self._listener is not None:
            return

        def _on_req(req) -> None:
            u = getattr(req, "url", "")
            if self._video_filter(u):
                self.captured_videos.append(u)

        self._listener = _on_req
        page.on("request", _on_req)

    def detach_video_capture(self) -> None:
        if self.page is not None and self._listener is not None:
            try:
                self.page.remove_listener("request", self._listener)
            except Exception:
                pass
        self._listener = None

    @staticmethod
    def _count_dialogs(page: Page) -> int:
        try:
            return int(page.evaluate("() => document.querySelectorAll('[role=\"dialog\"]').length") or 0)
        except Exception:
            return 0

    def bind_loaded_page(self, page: Page) -> None:
        self.page = page
        self.final_url = page.url
        self.identity_key = _post_identity_key(page.url)
        self.initial_dialog_count = self._count_dialogs(page)

    def is_on_target(self) -> bool:
        if self.page is None or self.identity_key is None:
            return False
        return _post_identity_key(getattr(self.page, "url", "") or "") == self.identity_key

    def can_reuse_page(self) -> bool:
        if not self.is_on_target() or self.page is None:
            return False
        return self._count_dialogs(self.page) <= self.initial_dialog_count

    can_reuse_for_comments = can_reuse_page

    def close(self) -> None:
        self.detach_video_capture()
        if self.page is not None:
            pg = self.page
            self.page = None
            try:
                pg.close()
            except Exception as exc:
                _log.debug("shared page.close 실패 — %s", type(exc).__name__)


def _is_reel_url(url: str | None) -> bool:
    """URL 경로가 /reel/<id> 또는 /reels/<id> 형식인지 판별."""
    if not url:
        return False
    return bool(_REEL_URL_PATH_RE.fullmatch(urlsplit(url).path))


def raise_if_login_required(page: Page, *, body_hint: str | None = None) -> None:
    """실제 화면에 로그인 창·비밀번호 폼이나 보안 확인(캡차)·계정 경고·일시 차단 화면이 떴으면 즉시 예외를 발생시킨다."""
    url = getattr(page, "url", "") or ""
    if url:
        path = urlsplit(url).path
        if re.match(r"^/(?:login|recover)(?:/|\.php|$)", path, re.I):
            raise auth.AuthError(
                f"로그인이 필요합니다 — Facebook 로그인 화면으로 이동했습니다. {auth._LOGIN_HINT}"
            )
        if re.match(r"^/(?:checkpoint|two_step_verification|two_factor)(?:/|\.php|$)", path, re.I):
            raise FacebookBlockError("account_warning")
    try:
        detected = page.evaluate(_DETECT_LOGIN_WALL_JS, body_hint or "")
    except Exception:
        return
    if not detected:
        return
    if detected is True or detected == "auth_required":
        raise auth.AuthError(
            f"로그인이 필요합니다 — Facebook 로그인 창이 감지되었습니다. {auth._LOGIN_HINT}"
        )
    if isinstance(detected, str):
        raise FacebookBlockError(detected)


def _wait_dom_growth(page: Page, count_js: str, before_count: int) -> int:
    """클릭 뒤 DOM 항목 수가 늘어나거나 로딩 표시가 끝날 때까지 짧게 폴링한다."""
    latest = before_count
    for _ in range(_POLL_MAX_STEPS):
        page.wait_for_timeout(_POLL_STEP_MS)
        try:
            state = page.evaluate(count_js)
        except Exception:
            break
        latest = int(state.get("count") or 0)
        loading = bool(state.get("loading"))
        if latest > before_count and not loading:
            return latest
    return latest


def switch_comments_to_all(page: Page, *, scope_selector: str | None = None,
                           body_hint: str | None = None) -> bool:
    """댓글 정렬이 '관련성 높은 댓글'(Most relevant)이면 메뉴에서 '모든 댓글'(All comments)로 전환한다."""
    origin = _origin_key(getattr(page, "url", "") or "")
    find_sort_js = (
        "({scopeSel, captionHint}) => {"
        + _RESOLVE_POST_COMMENT_SCOPE_JS
        + r"""
        const relRe = /^(?:관련성\s*높은\s*댓글|Most\s+relevant)(?:[\s▾▼]|$)/i;
        if (scopeSel) {
            const root = document.querySelector(scopeSel);
            if (!root) return false;
            for (const btn of root.querySelectorAll('[role="button"], button')) {
                if (btn.closest('[role="article"], a[href]') || btn.querySelector('a[href]')) continue;
                if (!btn.getClientRects || btn.getClientRects().length === 0) continue;
                const txt = (btn.innerText || "").replace(/\s+/g, " ").trim();
                const aria = (btn.getAttribute("aria-label") || "").trim();
                if (relRe.test(txt) || relRe.test(aria)) { btn.click(); return true; }
            }
            return false;
        }
        const scope = resolvePostScope(captionHint);
        if (!scope.controlRoot) return false;
        for (const btn of scope.controlRoot.querySelectorAll('[role="button"], button')) {
            if (!scope.allowControlBtn(btn)) continue;
            const txt = (btn.innerText || "").replace(/\s+/g, " ").trim();
            const aria = (btn.getAttribute("aria-label") || "").trim();
            if (relRe.test(txt) || relRe.test(aria)) { btn.click(); return true; }
        }
        return false;
    }"""
    )
    try:
        clicked_sort = bool(
            page.evaluate(find_sort_js, {"scopeSel": scope_selector, "captionHint": body_hint or ""})
        )
    except Exception:
        return False
    if not clicked_sort:
        return False

    page.wait_for_timeout(_POLL_STEP_MS * 2)
    if _origin_key(getattr(page, "url", "") or "") != origin:
        _log.warning("댓글 정렬 클릭 뒤 경로가 바뀌어 중단함 %s", _redact(getattr(page, "url", "")))
        return False
    raise_if_login_required(page, body_hint=body_hint)

    pick_all_js = r"""() => {
        const allStartRe = /^(?:모든\s*댓글|All\s+comments)/i;
        const sels = [
            '[role="menuitem"]',
            '[role="menuitemradio"]',
            '[role="option"]',
            '[role="menu"] [role="button"]',
            '[role="listbox"] [role="button"]',
            '[role="dialog"] [role="button"]',
        ];
        for (const sel of sels) {
            for (const item of document.querySelectorAll(sel)) {
                if (item.closest('[role="article"], a[href]') || item.querySelector('a[href]')) continue;
                if (!item.getClientRects || item.getClientRects().length === 0) continue;
                const txt = (item.innerText || "").trim();
                const aria = (item.getAttribute("aria-label") || "").trim();
                if ((txt && allStartRe.test(txt)) || (aria && allStartRe.test(aria))) {
                    item.click();
                    return true;
                }
            }
        }
        return false;
    }"""
    picked = False
    for _ in range(6):
        try:
            if page.evaluate(pick_all_js):
                picked = True
                break
        except Exception:
            break
        page.wait_for_timeout(_POLL_STEP_MS)
    if not picked:
        return False

    # 정렬 전환 직후 로딩 스켈레톤이 사라질 때까지 짧게 대기
    wait_ready_js = r"""(scopeSel) => {
        const root = scopeSel ? document.querySelector(scopeSel) : document;
        if (!root) return true;
        const loadRe = /읽어들이는\s*중|loading/i;
        for (const a of root.querySelectorAll('[role="article"], [role="status"]')) {
            const aria = (a.getAttribute("aria-label") || "").trim();
            const txt = (a.innerText || "").trim();
            if (loadRe.test(aria) || loadRe.test(txt)) return false;
        }
        return true;
    }"""
    for _ in range(_POLL_MAX_STEPS):
        page.wait_for_timeout(_POLL_STEP_MS)
        try:
            if page.evaluate(wait_ready_js, scope_selector):
                break
        except Exception:
            break
    if _origin_key(getattr(page, "url", "") or "") != origin:
        _log.warning("모든 댓글 선택 뒤 경로가 바뀌어 중단함 %s", _redact(getattr(page, "url", "")))
        return False
    raise_if_login_required(page, body_hint=body_hint)
    return True


def expand_more_comments(page: Page, *, scope_selector: str | None = None,
                         limit: int | None = None, is_reel: bool = False,
                         body_hint: str | None = None) -> tuple[int, bool, bool]:
    """'댓글 더 보기' 버튼을 더 나올 것이 없거나 눌러도 늘지 않을 때까지 누른다(개수 상한 없음).

    사용자가 limit을 지정한 때만 최상위(또는 후보) 댓글 수가 limit에 닿으면 멈춘다.
    반환: (more_clicks, stopped_no_growth, interrupted).
    """
    origin = _origin_key(getattr(page, "url", "") or "")
    more_clicks = 0
    stopped_no_growth = False
    interrupted = False

    inspect_js = (
        "({scopeSel, isReel, captionHint, doClick}) => {"
        + _RESOLVE_POST_COMMENT_SCOPE_JS
        + r"""
        const loadRe = /읽어들이는\s*중|loading/i;
        const replyAriaRe = /^(?:.+?\s*전에\s+.+?님의\s*댓글에\s+.+?님이\s*남긴\s*답글|Reply by\s+.+?\s+to\s+.+?'s comment\s+.+?\s+ago)$/i;
        const moreRe = /^(?:댓글\s*(?:[\d,]+\s*개\s*)?더\s*보기|이전\s*댓글\s*(?:더\s*)?보기|(?:View|See)\s+(?:more|previous)\s+comments(?:\s*\([\d,]+\))?)$/i;
        if (isReel || scopeSel) {
            const root = scopeSel ? document.querySelector(scopeSel) : document;
            if (!root) return {total: 0, topCount: 0, loading: false, clicked: false};
            let validTotal = 0;
            let topCount = 0;
            let loading = false;
            for (const a of root.querySelectorAll('[role="article"]')) {
                const aria = (a.getAttribute("aria-label") || "").trim();
                const txt = (a.innerText || "").trim();
                if (a.getAttribute("role") === "status" || loadRe.test(aria) || loadRe.test(txt)) {
                    loading = true;
                    continue;
                }
                if (!txt) continue;
                validTotal += 1;
                if (!replyAriaRe.test(aria)) topCount += 1;
            }
            let clicked = false;
            if (doClick) {
                for (const btn of root.querySelectorAll('[role="button"], button')) {
                    if (btn.closest('[role="article"], a[href]') || btn.querySelector('a[href]')) continue;
                    if (!btn.getClientRects || btn.getClientRects().length === 0) continue;
                    const txt = (btn.innerText || "").replace(/\s+/g, " ").trim();
                    if (moreRe.test(txt)) { btn.click(); clicked = true; break; }
                }
            }
            return {total: validTotal, topCount, loading, clicked};
        }
        const scope = resolvePostScope(captionHint);
        if (!scope.controlRoot) return {total: 0, topCount: 0, loading: false, clicked: false};
        let validTotal = 0;
        let loading = false;
        for (const a of scope.commentArticles) {
            const aria = (a.getAttribute("aria-label") || "").trim();
            const txt = (a.innerText || "").trim();
            if (a.getAttribute("role") === "status" || loadRe.test(aria) || loadRe.test(txt)) {
                loading = true;
                continue;
            }
            if (txt) validTotal += 1;
        }
        let clicked = false;
        if (doClick) {
            for (const btn of scope.controlRoot.querySelectorAll('[role="button"], button')) {
                if (!scope.allowControlBtn(btn)) continue;
                const txt = (btn.innerText || "").replace(/\s+/g, " ").trim();
                if (moreRe.test(txt)) { btn.click(); clicked = true; break; }
            }
        }
        return {total: validTotal, topCount: validTotal, loading, clicked};
    }"""
    )

    while True:
        try:
            pre = page.evaluate(
                inspect_js,
                {"scopeSel": scope_selector, "isReel": is_reel, "captionHint": body_hint or "", "doClick": False},
            )
        except Exception:
            interrupted = True
            break
        if limit is not None and int(pre.get("topCount") or 0) >= limit:
            break
        before_total = int(pre.get("total") or 0)
        try:
            step = page.evaluate(
                inspect_js,
                {"scopeSel": scope_selector, "isReel": is_reel, "captionHint": body_hint or "", "doClick": True},
            )
        except Exception:
            interrupted = True
            break
        if not step.get("clicked"):
            break
        more_clicks += 1
        if _origin_key(getattr(page, "url", "") or "") != origin:
            _log.warning("댓글 더 보기 클릭 뒤 경로가 바뀌어 중단함 %s", _redact(getattr(page, "url", "")))
            interrupted = True
            break
        raise_if_login_required(page, body_hint=body_hint)

        grew = False
        for _ in range(_POLL_MAX_STEPS):
            page.wait_for_timeout(_POLL_STEP_MS)
            try:
                cur = page.evaluate(
                    inspect_js,
                    {"scopeSel": scope_selector, "isReel": is_reel, "captionHint": body_hint or "", "doClick": False},
                )
            except Exception:
                interrupted = True
                break
            if int(cur.get("total") or 0) > before_total and not cur.get("loading"):
                grew = True
                break
        if interrupted:
            break
        if not grew:
            stopped_no_growth = True
            break

    return more_clicks, stopped_no_growth, interrupted


def expand_collapsed_replies(page: Page, *, scope_selector: str | None = None,
                             max_expand: int | None = None,
                             limit: int | None = None,
                             body_hint: str | None = None) -> tuple[int, bool, bool]:
    """접힌 답글 버튼을 펼쳐 답글을 로드한다.

    max_expand=None이면 상한 없이 미시도 접힌 답글 버튼이 더 없을 때까지 누른다.
    일반 글에서 limit이 주어졌으면 본문 이후 댓글 후보가 limit에 닿는 즉시 멈춘다.
    같은 텍스트 상태로 반응하지 않는 버튼은 재클릭하지 않아 무한 루프를 막는다.
    반환: (clicked_count, expand_hit_cap, expand_interrupted).
    """
    if max_expand == 0:
        return 0, False, False

    origin = _origin_key(getattr(page, "url", "") or "")
    clicked = 0
    expand_hit_cap = False
    expand_interrupted = False

    click_reply_js = (
        "({scopeSel, captionHint, doClick}) => {"
        + _RESOLVE_POST_COMMENT_SCOPE_JS
        + r"""
        const replyRe = /^(?![\s\S]*(?:숨기|\bhide\b|답글\s*달기))[\s\S]*(?:답글\s*[\d,]+\s*개|답글\s*(?:모두\s*)?더\s*보기|이전\s*답글\s*(?:더\s*)?보기|[\d,]+\s*repl(?:y|ies)|(?:view|see)\s+(?:all\s+|more\s+|previous\s+)?replies)/i;
        const loadRe = /읽어들이는\s*중|loading/i;
        if (scopeSel) {
            const root = document.querySelector(scopeSel);
            if (!root) return {articles: 0, postCandidates: 0, remaining: 0, clicked: false};
            const articles = root.querySelectorAll('[role="article"]').length;
            const candidates = [];
            for (const btn of root.querySelectorAll('[role="button"], button')) {
                if (btn.closest('[role="article"], a[href]') || btn.querySelector('a[href]')) continue;
                if (!btn.getClientRects || btn.getClientRects().length === 0) continue;
                const txt = (btn.innerText || "").replace(/\s+/g, " ").trim();
                if (!txt || !replyRe.test(txt) || btn.getAttribute("data-sipher-reply-clicked") === txt) continue;
                candidates.push({btn, txt});
            }
            let didClick = false;
            if (doClick && candidates.length > 0) {
                candidates[0].btn.setAttribute("data-sipher-reply-clicked", candidates[0].txt);
                candidates[0].btn.click();
                didClick = true;
            }
            return {articles, postCandidates: articles, remaining: candidates.length, clicked: didClick};
        }
        const scope = resolvePostScope(captionHint);
        if (!scope.controlRoot) return {articles: 0, postCandidates: 0, remaining: 0, clicked: false};
        const postCandidates = scope.commentArticles.filter(a => {
            const aria = (a.getAttribute("aria-label") || "").trim();
            const txt = (a.innerText || "").trim();
            return Boolean(txt) && a.getAttribute("role") !== "status" && !loadRe.test(aria) && !loadRe.test(txt);
        }).length;
        const candidates = [];
        for (const btn of scope.controlRoot.querySelectorAll('[role="button"], button')) {
            if (!scope.allowControlBtn(btn)) continue;
            const txt = (btn.innerText || "").replace(/\s+/g, " ").trim();
            if (!txt || !replyRe.test(txt) || btn.getAttribute("data-sipher-reply-clicked") === txt) continue;
            candidates.push({btn, txt});
        }
        let didClick = false;
        if (doClick && candidates.length > 0) {
            candidates[0].btn.setAttribute("data-sipher-reply-clicked", candidates[0].txt);
            candidates[0].btn.click();
            didClick = true;
        }
        return {articles: scope.commentArticles.length, postCandidates, remaining: candidates.length, clicked: didClick};
    }"""
    )

    while True:
        try:
            probe = page.evaluate(
                click_reply_js,
                {"scopeSel": scope_selector, "captionHint": body_hint or "", "doClick": False},
            )
        except Exception as exc:
            _log.debug("답글 확장 상태 조회 실패 — %s", type(exc).__name__)
            expand_interrupted = True
            break

        remaining = int(probe.get("remaining") or 0)
        if remaining == 0:
            break
        if scope_selector is None and limit is not None and int(probe.get("postCandidates") or 0) >= limit:
            expand_hit_cap = True
            break
        if max_expand is not None and clicked >= max_expand:
            expand_hit_cap = True
            break

        try:
            step = page.evaluate(
                click_reply_js,
                {"scopeSel": scope_selector, "captionHint": body_hint or "", "doClick": True},
            )
        except Exception as exc:
            _log.debug("답글 확장 탐색/클릭 실패 — %s", type(exc).__name__)
            expand_interrupted = True
            break

        if not step.get("clicked"):
            break

        before_articles = int(step.get("articles") or 0)
        clicked += 1
        if _origin_key(getattr(page, "url", "") or "") != origin:
            _log.warning("답글 확장 클릭 뒤 경로가 바뀌어 중단함 %s", _redact(getattr(page, "url", "")))
            expand_interrupted = True
            break
        raise_if_login_required(page, body_hint=body_hint)

        for _ in range(8):
            page.wait_for_timeout(_POLL_STEP_MS)
            try:
                cur = page.evaluate(
                    click_reply_js,
                    {"scopeSel": scope_selector, "captionHint": body_hint or "", "doClick": False},
                )
            except Exception:
                expand_interrupted = True
                break
            if int(cur.get("articles") or 0) > before_articles:
                break
        if expand_interrupted:
            break

    return clicked, expand_hit_cap, expand_interrupted


def _parse_reel_comment_aria(aria_label: str) -> dict:
    """릴스 댓글/답글 aria-label(ko-KR/en-US) → 구조 dict."""
    text = (aria_label or "").strip()
    m = _REEL_REPLY_ARIA_KO_RE.match(text)
    if m:
        return {
            "is_reply": True,
            "author": m.group("author").strip() or None,
            "reply_to_author": m.group("parent_author").strip() or None,
            "relative_time": m.group("time").strip() or None,
        }
    m = _REEL_COMMENT_ARIA_KO_RE.match(text)
    if m:
        return {
            "is_reply": False,
            "author": m.group("author").strip() or None,
            "reply_to_author": None,
            "relative_time": m.group("time").strip() or None,
        }
    m = _REEL_REPLY_ARIA_EN_RE.match(text)
    if m:
        return {
            "is_reply": True,
            "author": m.group("author").strip() or None,
            "reply_to_author": m.group("parent_author").strip() or None,
            "relative_time": m.group("time").strip() or None,
        }
    m = _REEL_COMMENT_ARIA_EN_RE.match(text)
    if m:
        return {
            "is_reply": False,
            "author": m.group("author").strip() or None,
            "reply_to_author": None,
            "relative_time": m.group("time").strip() or None,
        }
    return {"is_reply": False, "author": None, "reply_to_author": None, "relative_time": None}


def _extract_comment_id(href: str | None) -> str | None:
    """comment_id 쿼리 값만 안전하게 추출(없으면 None)."""
    if not href:
        return None
    try:
        vals = parse_qs(urlsplit(href).query).get("comment_id")
    except ValueError:
        return None
    return vals[0].strip() if vals and vals[0].strip() else None


def _parse_counter_pair(text: str | None) -> tuple[int | None, int | None]:
    """'57개 중 6개' 또는 '6 of 57' → (shown_count, total_count)."""
    if not text:
        return None, None
    m = _COUNTER_KO_RE.search(text)
    if m:
        return int(m.group(2).replace(",", "")), int(m.group(1).replace(",", ""))
    m = _COUNTER_EN_RE.search(text)
    if m:
        return int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
    return None, None


def _parse_collapsed_reply_count(text: str | None) -> int:
    """접힌 답글 버튼 텍스트에서 답글 개수 추출(없으면 0)."""
    if not text:
        return 0
    m = _COLLAPSED_REPLY_COUNT_RE.search(text)
    if not m:
        return 0
    num = m.group(1) or m.group(2)
    return int(num.replace(",", "")) if num else 0


def _parse_comment_button_count(aria_label: str | None) -> int | None:
    """우측 댓글 버튼 aria-label('댓글, 댓글 107개' 등)에서 숫자 추출."""
    if not aria_label:
        return None
    m = _COMMENT_BTN_COUNT_RE.search(aria_label)
    if not m:
        return None
    num = m.group(1) or m.group(2)
    return int(num.replace(",", "")) if num else None


def resolve_target(target: str) -> str:
    """프로필 ID 또는 FB URL → 정규 FB URL. facebook.com 외 호스트는 거부(임의 goto/SSRF 차단)."""
    if target.startswith(("http://", "https://")):
        if not _ALLOWED_TARGET_HOST.match(target):
            raise ValueError(f"facebook.com URL이 아닙니다: {_redact(target)!r}")
        return target
    if not _VALID_PROFILE.fullmatch(target):
        raise ValueError(f"유효하지 않은 프로필/페이지 ID: {target!r}")
    return f"https://www.facebook.com/{target}"


def _img_ext(url: str) -> str:
    m = _EXT_RE.search(_redact(url))
    if m:
        return "." + m.group(1).lower()
    _log.debug("확장자 추출 실패 — .jpg 가정: %s", _redact(url))
    return ".jpg"


def _img_filename(url: str) -> str:
    """쿼리 제거 base URL 해시 기반 파일명 — 재실행 시 동일 사진 dedup/skip."""
    base = _redact(url)
    h = hashlib.md5(base.encode("utf-8")).hexdigest()[:12]  # noqa: S324 (파일명 dedup용, 보안 해시 아님)
    return f"fb_{h}{_img_ext(url)}"


def _atomic_write(out: Path, data: bytes) -> bool:
    """tmp에 쓰고 rename — 중단 시 부분 파일이 최종 경로에 안 남게."""
    tmp = out.with_suffix(out.suffix + ".tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(out)
        return True
    except OSError as exc:  # 디스크 풀/권한 — 네트워크 실패와 구분되게 warning(로컬 경로는 비밀 아님)
        _log.warning("파일 쓰기 실패 %s — %s: %s", out.name, type(exc).__name__, exc)
        try:
            tmp.unlink(missing_ok=True)
        except OSError as ue:
            _log.debug("tmp 정리 실패 %s — %s", tmp.name, type(ue).__name__)
        return False


def download_image(req: APIRequestContext, url: str, media_dir: Path,
                   *, timeout_ms: int = 30000) -> str | None:
    """인증 컨텍스트로 이미지 1장 다운로드 → 로컬 경로(str) 또는 None.

    호스트 화이트리스트(SSRF) → 재실행 skip → 크기 상한(content-length 사전 + body 사후)
    → 원자적 쓰기. FB CDN URL은 단명하므로 발견 즉시 호출돼야 한다.

    ⚠️ Playwright APIResponse.body()는 스트리밍 미지원(전체를 메모리에 적재). content-length
    헤더가 있으면 body 받기 전 차단하지만, 헤더 누락 시엔 일단 메모리에 받은 뒤 사후 차단한다
    (Naver의 urllib 청크 스트리밍과 달리 한계). FB 사진은 단건이라 실무상 위험은 낮다.
    """
    if not _ALLOWED_CDN_HOST.match(url):
        _log.debug("이미지 호스트 비허용 — skip: %s", _redact(url))
        return None
    out = media_dir / _img_filename(url)
    if out.exists() and out.stat().st_size > 100:
        return str(out)  # 이미 받음(재실행 안전)
    try:
        resp = req.get(url, timeout=timeout_ms)
    except Exception as exc:  # Playwright 네트워크/타임아웃 — 예외 메시지에 URL 섞일 수 있어 type만
        _log.warning("이미지 요청 실패 %s — %s", _redact(url), type(exc).__name__)
        _log.debug("이미지 요청 예외 상세", exc_info=True)
        return None
    if resp.status != 200:
        _log.debug("이미지 HTTP %s — skip %s", resp.status, _redact(url))
        return None
    clen = resp.headers.get("content-length")
    if clen and clen.isdigit() and int(clen) > _MAX_IMG:  # 사전 차단(body 받기 전)
        _log.warning("이미지 크기상한 초과(content-length=%s) — skip %s", clen, _redact(url))
        return None
    try:
        body = resp.body()
    except Exception as exc:
        _log.warning("이미지 본문 읽기 실패 %s — %s", _redact(url), type(exc).__name__)
        _log.debug("이미지 본문 예외 상세", exc_info=True)
        return None
    if len(body) < 100:  # 1x1 픽셀/에러 플레이스홀더
        _log.debug("이미지 본문 과소(%dB) — skip %s", len(body), _redact(url))
        return None
    if len(body) > _MAX_IMG:  # content-length 누락 대비 사후 방어
        _log.warning("이미지 크기상한 초과(%dB) — skip %s", len(body), _redact(url))
        return None
    return str(out) if _atomic_write(out, body) else None


def _parse_count(text: str, pattern: re.Pattern) -> int | None:
    m = pattern.search(text)
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:  # 정규식이 매칭했으나 변환 실패 — 방어적
        return None


def _post_key(post: dict) -> str | None:
    """중복 판정 키 — permalink 우선, 없으면 본문 머리말 + 이미지 수(약한 dedup)."""
    permalink = post.get("permalink")
    if permalink:
        return _redact(permalink)
    text = (post.get("text") or "")[:80]
    if not text:
        return None  # permalink·본문 둘 다 없으면 빈 카드 — skip
    return text + "|" + str(len(post.get("images") or []))


def _parse_comment_text(raw_text: str) -> dict:
    """댓글 article raw innerText → {author, text, likes}. 순수 함수(Playwright 미의존, pytest 가능).

    de-risk spike 실측 패턴: 첫 줄=작성자명, 마지막 줄들에 시간/좋아요/답글달기/
    원본보기/좋아요수가 붙어 나온다(예: "작성자\\n메시지\\n15시간\\n좋아요\\n답글 달기\\n
    원본 보기(영어)\\n9"). 뒤에서부터 후행 메타 라인을 제거하고, 남은 중간 라인을 본문으로
    합친다. 좋아요수는 후행 메타 중 마지막 순수 숫자 라인으로 추정(있으면).
    본문이 비면(=메타만 남으면) 파싱 실패로 간주해 text=""(호출측이 skip 판단).

    round-14 M1 픽스(post-review): 순수 숫자 라인(`_COMMENT_META_LINE_RE`의 마지막 대안
    `\\d[\\d,]{0,9}`)은 "좋아요수" 전용 신호가 아니라 댓글 본문 자체가 짧은 숫자
    ("9", "50000")여도 매칭된다. 본문이 숫자 한 줄뿐인 케이스에서 그 줄까지
    좋아요로 pop해버리면 본문이 통째로 사라진다(데이터 손실). 이를 막기 위해 뒤에서부터
    이어지는 메타-매칭 구간(run)을 먼저 스캔해 그 **시작 경계**를 구조로 판정한다:
    진짜 메타 블록은 항상 비-숫자 UI 크롬 마커(시간/좋아요/답글달기/원본보기 등)로
    시작한다(예: "...메시지\\n15시간\\n좋아요\\n...\\n9" — 크롬 마커가 body 바로
    뒤에 붙고, 숫자(좋아요수)는 그 뒤에만 나온다). 그러므로 run을 body 쪽에서부터
    훑어 **첫 크롬 마커가 나오는 지점부터**만 메타로 인정하고, 그 앞의 순수 숫자
    라인(들)은 크롬 마커가 전혀 없거나 크롬 마커보다 body에 더 가까우면 본문으로
    되돌린다. 크롬 마커가 전혀 없는 run(숫자 라인만)은 메타 블록이 아니라 본문
    자체로 보고 pop하지 않는다.
    """
    lines = [ln.strip() for ln in (raw_text or "").split("\n") if ln.strip()]
    if not lines:
        return {"author": None, "text": "", "likes": None}

    author = lines[0]
    body_lines = lines[1:]

    # 1) 뒤에서부터 연속으로 _COMMENT_META_LINE_RE에 매칭되는 구간의 길이를 먼저 센다
    #    (아직 pop하지 않음 — 구조 판정 전용 lookahead).
    run_len = 0
    while run_len < len(body_lines) and _COMMENT_META_LINE_RE.match(body_lines[len(body_lines) - 1 - run_len]):
        run_len += 1

    if run_len == 0:
        return {"author": author or None, "text": "\n".join(body_lines).strip(), "likes": None}

    meta_run = body_lines[len(body_lines) - run_len:]  # body 쪽이 먼저, 끝(좋아요수)이 나중

    # 2) run 안에서 body 쪽부터 첫 비-숫자 크롬 마커의 위치를 찾는다. 그 앞(더 body에
    #    가까운 쪽)의 숫자 라인들은 메타가 아니라 본문으로 되돌린다.
    meta_start = None
    for idx, ln in enumerate(meta_run):
        if not ln.replace(",", "").isdigit():
            meta_start = idx
            break

    if meta_start is None:
        # run 전체가 숫자 라인뿐 — 크롬 마커가 전혀 없다. 진짜 메타 블록이 아니라
        # 본문(짧은 숫자형 댓글)일 가능성이 높으므로 pop하지 않는다.
        return {"author": author or None, "text": "\n".join(body_lines).strip(), "likes": None}

    real_meta = meta_run[meta_start:]  # 첫 크롬 마커부터 끝까지만 진짜 메타
    restored_prefix = meta_run[:meta_start]  # 크롬 마커 이전 숫자 라인 — 본문으로 복원

    # 3) 진짜 메타 구간만 pop. 좋아요수는 그 안의 순수 숫자 라인(뒤에서부터 첫 매칭)으로 추정.
    del body_lines[len(body_lines) - run_len:]
    body_lines.extend(restored_prefix)
    likes: int | None = None
    for ln in reversed(real_meta):
        if ln.replace(",", "").isdigit():
            try:
                likes = int(ln.replace(",", ""))
            except ValueError:  # 방어적(isdigit True인데 int 변환 실패는 사실상 불가)
                likes = None
            break

    text = "\n".join(body_lines).strip()
    return {"author": author or None, "text": text, "likes": likes}


def extract_comments(page: Page, caption_snippet: str | None = None, *,
                     max_expand: int | None = None,
                     limit: int | None = None) -> tuple[list[dict], str]:
    """현재 page(permalink 방문 완료)에서 댓글[] + 라벨을 추출. permalink 미방문 시 결과 미정.

    caption_snippet: 본문 article 식별용 캡션 텍스트 일부(§③ — 순수 인덱스 기반 구분은
    뉴스피드 오염에 취약하므로 필수 권장, 없으면 0번 article을 본문으로 방어적 가정).
    max_expand=None(기본)이면 정렬 전환('관련성 높은 댓글'→'모든 댓글'), '댓글 더 보기' 끝까지 클릭,
    접힌 답글 끝까지 펼치기를 수행한다. max_expand=0이면 클릭 없이 현재 DOM만 읽는다.
    limit이 지정되면 유효 댓글이 limit개에 도달할 때 중단한다.
    반환: (comments 원시 리스트[{author,text,likes,profile_href}], label).
    label ∈ {"collected", "partial", "none", "fetch_failed"}(round-16).
    """
    expand_hit_cap = False
    expand_interrupted = False  # 예외로 인한 강제 중단(미완료) — 자연완료(버튼 소진)와 구분
    stopped_no_growth = False
    has_real_page = hasattr(page, "url")

    if max_expand != 0:
        if has_real_page:
            raise_if_login_required(page, body_hint=caption_snippet)
            switch_comments_to_all(page, scope_selector=None, body_hint=caption_snippet)
            if max_expand is None:
                _, stopped_no_growth, more_interrupted = expand_more_comments(
                    page, scope_selector=None, limit=limit, is_reel=False, body_hint=caption_snippet
                )
                if more_interrupted:
                    expand_interrupted = True
            if limit != 1:
                _, expand_hit_cap, rep_interrupted = expand_collapsed_replies(
                    page, scope_selector=None, max_expand=max_expand, limit=limit, body_hint=caption_snippet
                )
                if rep_interrupted:
                    expand_interrupted = True
        else:
            # _FakePage 등 locator 전용 스텁 하위호환
            try:
                clicked = 0
                cap = max_expand if max_expand is not None else 1000
                for _ in range(cap):
                    buttons = page.locator("div[role='button'], span[role='button']").filter(
                        has_text=_REPLY_EXPAND_RE)
                    if buttons.count() == 0:
                        break
                    try:
                        buttons.first.click(timeout=_EXPAND_CLICK_TIMEOUT_MS)
                        clicked += 1
                        page.wait_for_timeout(_EXPAND_SETTLE_MS)
                    except Exception as exc:
                        _log.debug("답글 확장 클릭 실패(중단) — %s", type(exc).__name__)
                        expand_interrupted = True
                        break
                if max_expand is not None and clicked >= max_expand > 0:
                    expand_hit_cap = True
            except Exception as exc:
                _log.debug("답글 확장 탐색 실패(계속) — %s", type(exc).__name__)
                expand_interrupted = True

    try:
        raw = page.evaluate(_COLLECT_COMMENTS_JS, caption_snippet)
    except Exception as exc:
        _log.warning("댓글 article 평가 실패 — %s", type(exc).__name__)
        return [], "fetch_failed"  # round-16: 추출 자체 실패 — 빈 상태("none")와 구분

    raw_candidates = raw.get("candidates") or []
    body_matched = bool(raw.get("body_matched"))
    caption_given = bool(raw.get("caption_given"))
    has_more_btn = bool(raw.get("has_more_button"))
    collapsed_reply_btns = int(raw.get("collapsed_reply_threads") or 0)

    comments: list[dict] = []
    parse_fail = 0
    truncated_by_limit = False
    for cand in raw_candidates:
        if limit is not None and len(comments) >= limit:
            truncated_by_limit = True
            break  # 요청한 개수만큼 모았으면 조기 종료
        parsed = _parse_comment_text(cand.get("raw_text") or "")
        if not parsed["text"]:
            parse_fail += 1
            continue
        href = cand.get("profile_href")
        comments.append({
            "id": _redact(href) if href else None,
            "author": parsed["author"],
            "text": parsed["text"],
            "likes": parsed["likes"],
            "reply_count": 0,
            "media_paths": [],
            "profile_href": _redact(href) if href else None,
        })

    unexpanded_remains = (
        max_expand != 0
        and limit != 1
        and (stopped_no_growth or has_more_btn or collapsed_reply_btns > 0)
    )
    label = _decide_comments_label(
        raw_count=len(raw_candidates), comment_count=len(comments),
        expand_hit_cap=expand_hit_cap or (truncated_by_limit and limit != 1),
        expand_interrupted=expand_interrupted or unexpanded_remains,
        parse_fail=parse_fail, body_matched=body_matched, caption_given=caption_given,
    )
    if caption_given and not body_matched and comments:
        _log.debug("본문 캡션 매칭 실패 — idx0 폴백으로 댓글 수집(저신뢰 partial) %d건", len(comments))
    return comments, label


def open_reel_comments(page: Page, *, timeout_ms: int = 4000) -> bool:
    """릴스 댓글 패널([role="complementary"])이 닫혀 있으면 안전하게 1회 열어 본다.

    - 이미 패널이 열려 있으면 클릭하지 않고 True 반환.
    - 링크(a[href]) 안이거나 링크를 품은 버튼, 작성/스티커/GIF 등 입력 버튼은 누르지 않는다.
    - 클릭 뒤 스킴·호스트·포트·경로가 바뀌면 쿼리·프래그먼트를 가린 경고 후 False 반환.
    """
    try:
        already = page.evaluate(
            "() => Boolean(document.querySelector('div[role=\"complementary\"]'))"
        )
    except Exception:
        return False
    if already:
        return True

    origin = _origin_key(page.url)
    sel = (
        '[role="button"]:not(a[href] *):not(:has(a[href]))'
        '[aria-label^="댓글"], '
        '[role="button"]:not(a[href] *):not(:has(a[href]))'
        '[aria-label^="Comment"], '
        'button:not(a[href] *):not(:has(a[href]))[aria-label^="댓글"], '
        'button:not(a[href] *):not(:has(a[href]))[aria-label^="Comment"]'
    )
    try:
        loc = page.locator(sel)
        count = loc.count()
        target_btn = None
        fallback_btn = None
        for idx in range(count):
            btn = loc.nth(idx)
            aria = (btn.get_attribute("aria-label") or "").strip()
            if not aria or _COMMENT_OPEN_BTN_EXCLUDE_RE.search(aria):
                continue
            if not btn.is_visible(timeout=500):
                continue
            if _COMMENT_BTN_COUNT_RE.search(aria):
                target_btn = btn
                break
            if fallback_btn is None:
                fallback_btn = btn
        chosen = target_btn or fallback_btn
        clicked = False
        if chosen is not None:
            chosen.click(timeout=2000)
            clicked = True
            page.wait_for_timeout(400)
        if not clicked:
            return False
        if _origin_key(page.url) != origin:
            _log.warning("릴스 댓글 열기 클릭 뒤 경로가 바뀌어 중단함 %s", _redact(page.url))
            return False
        page.wait_for_selector('div[role="complementary"]', timeout=timeout_ms)
        return True
    except Exception as exc:
        _log.debug("릴스 댓글 열기 실패 — %s", type(exc).__name__)
        if _origin_key(page.url) != origin:
            _log.warning("릴스 댓글 열기 클릭 뒤 경로가 바뀌어 중단함 %s", _redact(page.url))
        return False


def extract_reel_comments(page: Page, *, max_expand: int | None = None,
                          limit: int | None = None,
                          return_meta: bool = False):
    """릴스 댓글 패널([role="complementary"])에서 최상위 댓글과 형제 [role="article"] 답글 추출.

    max_expand=None(기본)이면 정렬 전환('관련성 높은 댓글'→'모든 댓글'), '댓글 더 보기' 끝까지 클릭,
    접힌 답글 끝까지 펼치기를 수행한다. max_expand=0이면 클릭 없이 현재 DOM 스냅샷만 읽는다.
    반환: return_meta=False → (comments, label), return_meta=True → (comments, label, meta).
    """
    expand_hit_cap = False
    expand_interrupted = False
    sort_switched = False
    more_clicks = 0
    stopped_no_growth = False
    scope_sel = 'div[role="complementary"]'

    if max_expand != 0:
        has_panel = False
        try:
            has_panel = bool(
                page.evaluate("() => Boolean(document.querySelector('div[role=\"complementary\"]'))")
            )
        except Exception:
            has_panel = False
        if has_panel:
            sort_switched = switch_comments_to_all(page, scope_selector=scope_sel)
            if max_expand is None:
                more_clicks, stopped_no_growth, more_interrupted = expand_more_comments(
                    page, scope_selector=scope_sel, limit=limit, is_reel=True
                )
                if more_interrupted:
                    expand_interrupted = True
            if limit is None or (max_expand is not None and max_expand > 0):
                _, expand_hit_cap, rep_interrupted = expand_collapsed_replies(
                    page, scope_selector=scope_sel, max_expand=max_expand
                )
                if rep_interrupted:
                    expand_interrupted = True

    try:
        raw = page.evaluate(_COLLECT_REEL_COMMENTS_JS)
    except Exception as exc:
        _log.warning("릴스 댓글 패널 평가 실패 — %s", type(exc).__name__)
        meta = {"panel_present": False}
        return ([], "fetch_failed", meta) if return_meta else ([], "fetch_failed")

    panel_present = bool(raw.get("panel_present"))
    candidates = raw.get("candidates") or []
    counter_text = raw.get("counter_text")
    panel_shown, panel_total = _parse_counter_pair(counter_text)
    has_more = bool(raw.get("has_more_button"))
    button_comment_count = _parse_comment_button_count(raw.get("button_count_label"))
    total_collapsed_threads = int(raw.get("total_collapsed_reply_threads") or 0)

    # 스레드 블록별 최상위 댓글 수(블록 내 최상위 댓글이 1개일 때만 접힌 답글 버튼 귀속)
    parsed_items: list[tuple[dict, dict, dict]] = []
    block_top_counts: dict[int, int] = {}
    parse_fail = 0
    for cand in candidates:
        aria = _parse_reel_comment_aria(cand.get("aria_label") or "")
        fallback = _parse_comment_text(cand.get("raw_text") or "")
        badges = [b for b in (cand.get("badges") or []) if b]
        author = (cand.get("author_text") or "").strip() or aria["author"] or fallback["author"]
        if author in badges:
            author = aria["author"] or None
        text = (cand.get("body_text") or "").strip() or fallback["text"]
        if not text:
            parse_fail += 1
            continue
        parsed_items.append((cand, aria, {
            "author": author,
            "text": text,
            "likes": fallback["likes"],
            "badges": badges,
        }))
        if not aria["is_reply"]:
            bidx = cand.get("block_index", -1)
            if bidx >= 0:
                block_top_counts[bidx] = block_top_counts.get(bidx, 0) + 1

    comments: list[dict] = []
    top_indices: list[int] = []
    # (작성자, comments 인덱스 또는 None[limit 스킵], 최상위 부모 comments 인덱스 또는 None)
    seen_nodes: list[tuple[str | None, int | None, int | None]] = []
    seen_by_block: dict[int, list[int]] = {}
    top_node_by_block: dict[int, int] = {}
    top_node_by_pos: dict[int, int] = {}
    expanded_replies_by_parent: dict[int, int] = {}
    collapsed_replies_by_parent: dict[int, int] = {}
    top_level_count = 0
    expanded_reply_count = 0
    truncated_by_limit = False
    total_top_count = sum(1 for _, a, _ in parsed_items if not a["is_reply"])

    def _find_reply_parent_node(bidx: int, reply_to: str | None) -> int | None:
        if bidx in top_node_by_block:
            if reply_to:
                for nid in reversed(seen_by_block.get(bidx, ())):
                    if seen_nodes[nid][0] == reply_to:
                        return nid
                return None  # 유효한 블록 안에서는 타 블록 전역 폴백 금지
            return top_node_by_block[bidx]
        if bidx < 0:
            if reply_to:
                for nid in reversed(range(len(seen_nodes))):
                    if seen_nodes[nid][0] == reply_to:
                        return nid
                return None
            if len(top_indices) == 1:
                return top_node_by_pos[top_indices[0]]
        return None

    for cand, aria, info in parsed_items:
        is_reply = aria["is_reply"]
        bidx = cand.get("block_index", -1)
        if limit is not None:
            if is_reply:
                truncated_by_limit = True
                parent_nid = _find_reply_parent_node(bidx, aria["reply_to_author"])
                root_top_pos = seen_nodes[parent_nid][2] if parent_nid is not None else None
                if root_top_pos is not None:
                    expanded_replies_by_parent[root_top_pos] = (
                        expanded_replies_by_parent.get(root_top_pos, 0) + 1
                    )
                nid = len(seen_nodes)
                seen_nodes.append((info["author"], None, root_top_pos))
                if bidx >= 0:
                    seen_by_block.setdefault(bidx, []).append(nid)
                continue  # limit 지정 시 최상위 댓글만 반환하되 절단·답글 체인 집계 보존
            if top_level_count >= limit:
                truncated_by_limit = True
                break

        href = cand.get("profile_href")
        comment_id = _extract_comment_id(href) or (_redact(href) if href else None)
        parent_id: str | None = None
        root_top_pos: int | None = None

        if is_reply:
            parent_nid = _find_reply_parent_node(bidx, aria["reply_to_author"])
            if parent_nid is not None:
                parent_pos = seen_nodes[parent_nid][1]
                if parent_pos is not None:
                    parent_id = comments[parent_pos]["id"]
                root_top_pos = seen_nodes[parent_nid][2]
                if root_top_pos is not None:
                    expanded_replies_by_parent[root_top_pos] = (
                        expanded_replies_by_parent.get(root_top_pos, 0) + 1
                    )
            expanded_reply_count += 1

        entry = {
            "id": comment_id,
            "author": info["author"],
            "text": info["text"],
            "likes": info["likes"],
            "reply_count": 0,
            "media_paths": [],
            "profile_href": _redact(href) if href else None,
            "is_reply": is_reply,
            "parent_id": parent_id,
            "reply_to_author": aria["reply_to_author"],
            "relative_time": aria["relative_time"],
            "badges": info["badges"],
        }
        cur_pos = len(comments)
        comments.append(entry)
        nid = len(seen_nodes)
        node_root = root_top_pos if is_reply else cur_pos
        seen_nodes.append((info["author"], cur_pos, node_root))
        if bidx >= 0:
            seen_by_block.setdefault(bidx, []).append(nid)

        if not is_reply:
            top_indices.append(cur_pos)
            top_node_by_pos[cur_pos] = nid
            top_level_count += 1
            if bidx >= 0:
                top_node_by_block[bidx] = nid
            if (bidx >= 0 and block_top_counts.get(bidx) == 1) or (bidx < 0 and total_top_count == 1):
                collapsed_total = sum(
                    _parse_collapsed_reply_count(lbl)
                    for lbl in (cand.get("collapsed_reply_labels") or [])
                )
                if collapsed_total:
                    collapsed_replies_by_parent[cur_pos] = collapsed_total

    for pos in top_indices:
        comments[pos]["reply_count"] = (
            expanded_replies_by_parent.get(pos, 0) + collapsed_replies_by_parent.get(pos, 0)
        )

    if len(comments) == 0:
        if len(candidates) > 0 or (button_comment_count or 0) > 0:
            label = "fetch_failed"
        else:
            label = "none"
    else:
        panel_shortfall = (
            (panel_shown is not None and panel_total is not None and panel_shown < panel_total)
            or (panel_shown is None and panel_total is not None and panel_total > max(top_level_count, len(comments)))
        )
        incomplete = (
            expand_hit_cap
            or expand_interrupted
            or stopped_no_growth
            or parse_fail > 0
            or has_more
            or total_collapsed_threads > 0
            or truncated_by_limit
            or panel_shortfall
        )
        label = "partial" if incomplete else "collected"

    meta = {
        "panel_present": panel_present,
        "panel_counter_text": counter_text,
        "panel_shown_count": panel_shown,
        "panel_total_count": panel_total,
        "button_comment_count": button_comment_count,
        "has_more_button": has_more,
        "top_level_count": top_level_count,
        "expanded_reply_count": expanded_reply_count,
        "collapsed_reply_threads": total_collapsed_threads,
        "more_clicks": more_clicks,
        "stopped_no_growth": stopped_no_growth,
        "sort_switched": sort_switched,
    }
    return (comments, label, meta) if return_meta else (comments, label)


def scrape_profile(ctx: BrowserContext, target: str, *,
                   media_dir: str | Path | None = None,
                   max_scrolls: int = 300, scroll_pause: float = 2.2,
                   settle_rounds: int = 3) -> list[dict]:
    """프로필/페이지 타임라인 → 중간 post dict 리스트.

    ctx는 호출 측이 auth.authenticated_context로 연 **인증된** BrowserContext.
    media_dir 지정 시 발견 즉시 이미지 다운로드(CDN 만료 회피), 미지정 시 URL만 수집.
    영상은 URL만 기록(T4). 개별 포스트 예외는 잡아 로그 후 continue.
    """
    url = resolve_target(target)
    media: Path | None = None
    if media_dir is not None:
        media = Path(media_dir)
        media.mkdir(parents=True, exist_ok=True)

    page = ctx.new_page()
    posts: list[dict] = []
    seen_keys: set[str] = set()
    seen_img: set[str] = set()
    seen_vid: set[str] = set()
    img_ok = img_fail = eval_fail = 0

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        raise_if_login_required(page)
        try:
            page.wait_for_selector("div[role='main']", timeout=15000)
        except Exception as e:
            raise_if_login_required(page)
            # 로그인월/잘못된 URL — 명확히 실패(현재 URL은 redact)
            raise RuntimeError(
                f"main 컨테이너 미로딩 — 로그인월 또는 잘못된 URL일 수 있음 "
                f"(현재: {_redact(page.url)})"
            ) from e
        raise_if_login_required(page)

        last_height = 0
        stagnant = 0
        for i in range(max_scrolls):
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            time.sleep(scroll_pause)  # 정중함(불변식 4) + 지연 로딩 대기
            raise_if_login_required(page)
            new_height = page.evaluate("document.body.scrollHeight")
            if new_height == last_height:
                stagnant += 1
                if stagnant >= settle_rounds:
                    _log.debug("타임라인 끝 도달 scroll=%d", i)
                    break
            else:
                stagnant = 0
            last_height = new_height

            try:
                raw_posts = page.evaluate(_COLLECT_JS)
            except Exception as e:  # 페이지 평가 실패(네비게이션 중 등) — 이번 라운드 skip
                eval_fail += 1
                _log.debug("article 평가 실패 scroll=%d — %s", i, type(e).__name__)
                continue

            for raw in raw_posts:
                key = _post_key(raw)
                if not key or key in seen_keys:
                    continue
                seen_keys.add(key)

                images = list(dict.fromkeys(raw.get("images") or []))  # 순서보존 dedup
                videos = list(dict.fromkeys(raw.get("videos") or []))
                local_images: list[str] = []
                if media is not None:
                    for iurl in images:
                        ibase = _redact(iurl)
                        if ibase in seen_img:
                            continue
                        seen_img.add(ibase)
                        saved = download_image(ctx.request, iurl, media)
                        if saved:
                            local_images.append(saved)
                            img_ok += 1
                        else:
                            img_fail += 1

                fresh_videos = [v for v in videos if _redact(v) not in seen_vid]
                seen_vid.update(_redact(v) for v in fresh_videos)

                text = html.unescape(raw.get("text") or "")
                posts.append({
                    "permalink": raw.get("permalink"),
                    "text": text,
                    "image_urls": images,
                    "video_urls": fresh_videos,
                    "local_images": local_images,
                    "image_label": "article_cdn" if local_images else "none",
                    "likes": _parse_count(text, _LIKES_RE),
                    "comments": _parse_count(text, _COMMENTS_RE),
                })

            if i % 10 == 0:
                _log.debug("scroll %d/%d posts=%d imgs=%d ok/%d fail vids=%d",
                           i + 1, max_scrolls, len(posts), img_ok, img_fail, len(seen_vid))
    finally:
        try:
            page.close()
        except Exception as e:
            _log.debug("page.close 실패 — %s", type(e).__name__)

    if img_fail:
        _log.warning("이미지 %d/%d 다운로드 실패 target=%s",
                     img_fail, img_ok + img_fail, _redact(url))
    if eval_fail:  # article 평가 실패가 누적되면 수집 누락 가능 — debug 합산을 가시화(P2)
        _log.warning("article 평가 %d회 실패(일부 라운드 수집 누락 가능) target=%s",
                     eval_fail, _redact(url))
    if not posts:
        # 0건은 빈 프로필일 수도, 로그인월/차단/DOM 변경일 수도 있다 — 조용한 빈 반환 금지(P1)
        _log.warning(
            "수집 0건 — 빈 프로필이거나 로그인월/접근차단/FB DOM 변경일 수 있음. "
            "target=%s (인증 세션·URL 확인)", _redact(url))
    _log.info("수집 완료 posts=%d imgs=%d vids=%d", len(posts), img_ok, len(seen_vid))
    return posts


def enrich_post_comments(ctx: BrowserContext, permalink: str, *,
                         caption_snippet: str | None = None,
                         max_expand: int | None = None,
                         limit: int | None = None,
                         _visit: _PostVisit | None = None) -> dict:
    """permalink 1건 → 댓글 보강 결과 dict(round-14). enrich_post_images와 동일 골격.

    _visit이 주어지고 대상 페이지가 이탈·오버레이 없이 그대로 열려 있으면 재방문(goto) 없이
    같은 탭에서 곧바로 댓글을 수집하고, 단독 호출(_visit=None)이나 중간 이탈 시에만 페이지를 로드한다.
    로그인 창(AuthError) 및 보안 확인·계정 경고·일시 차단(FacebookBlockError)은 즉시 전파한다.
    기본값(max_expand=None, limit=None)에서는 정렬을 '모든 댓글'로 전환하고 '댓글 더 보기'와
    접힌 답글을 더 나올 것이 없을 때까지 끝까지 펼쳐 수집한다.
    """
    url = resolve_target(permalink)  # facebook.com 외 거부(입력검증/SSRF) — extract_comments 진입 전 방어
    owns_page = _visit is None or _visit.page is None
    page = ctx.new_page() if owns_page else _visit.page
    assert page is not None
    reused = False
    if not owns_page and _visit is not None:
        raise_if_login_required(page, body_hint=caption_snippet)
        reused = _visit.can_reuse_page()
    comments: list[dict] = []
    label = "none"
    mode = "first_only" if limit == 1 else ("limited" if limit is not None else "all")
    _log.info(
        "댓글 보강 시작 — %s %s",
        "열린 페이지 재사용" if reused else "페이지 로딩",
        _redact(url),
    )
    try:
        if not reused:
            target_url = (_visit.final_url if (_visit is not None and _visit.final_url) else None) or url
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            if _visit is not None:
                _visit.bind_loaded_page(page)
        if _is_reel_url(page.url) or _is_reel_url(url):
            origin = _origin_key(page.url)
            if not reused:
                try:
                    page.wait_for_selector(
                        'div[role="complementary"], div[role="main"]', timeout=8000
                    )
                except Exception:
                    _log.debug("릴스 컨테이너 미로딩(계속) %s", _redact(url))
                page.wait_for_timeout(400)
            raise_if_login_required(page, body_hint=caption_snippet)
            open_reel_comments(page)
            raise_if_login_required(page, body_hint=caption_snippet)
            if _origin_key(page.url) != origin:
                return {
                    "comments": [],
                    "comments_label": "fetch_failed",
                    "comment_collection_mode": "reel_panel",
                    "comments_meta": {"panel_present": False, "navigated_away": True},
                }
            reel_comments, reel_label, reel_meta = extract_reel_comments(
                page, max_expand=max_expand, limit=limit, return_meta=True
            )
            _log.info(
                "릴스 댓글 보강 완료 comments=%d label=%s panel_total=%s",
                len(reel_comments),
                reel_label,
                reel_meta.get("panel_total_count"),
            )
            return {
                "comments": reel_comments,
                "comments_label": reel_label,
                "comment_collection_mode": "reel_panel",
                "comments_meta": reel_meta,
            }

        snippet = caption_snippet or None
        if not reused:
            try:
                page.wait_for_selector('div[role="article"]', timeout=8000)
            except Exception:
                _log.debug("article 미로딩(댓글 보강 계속 시도) %s", _redact(url))
            page.wait_for_timeout(900)  # 지연로딩 정중 대기(scroll_pause와 동일 원칙)
            raise_if_login_required(page, body_hint=snippet)
            if snippet:
                from . import refetch_images as _ri

                pre_u = page.url
                pre_k = _post_identity_key(pre_u)
                pre_d = _PostVisit._count_dialogs(page)
                _ri.click_see_more(page, owner_token=_ri._owner_token(pre_u))
                raise_if_login_required(page, body_hint=snippet)
                if _post_identity_key(page.url) != pre_k or _PostVisit._count_dialogs(page) > pre_d:
                    page.goto(pre_u, wait_until="domcontentloaded", timeout=30000)
                    try:
                        page.wait_for_selector('div[role="article"]', timeout=8000)
                    except Exception:
                        pass
                    page.wait_for_timeout(400)
                    raise_if_login_required(page)
                    if _visit is not None:
                        _visit.bind_loaded_page(page)
                        snippet = _visit.collapsed_snippet
                    else:
                        snippet = None
        else:
            raise_if_login_required(page, body_hint=snippet)

        comments, label = extract_comments(page, snippet, max_expand=max_expand, limit=limit)
    except (auth.AuthError, FacebookBlockError):
        raise
    except Exception as exc:  # 페이지 로딩/네비게이션 실패 — 댓글 보강만 실패, 전체 fetch는 죽이지 않음
        _log.warning("댓글 보강 실패 %s — %s", _redact(url), type(exc).__name__)
        label = "fetch_failed"  # round-16: 로딩 실패 = 추출 실패, 빈 상태("none") 아님
    finally:
        if owns_page:
            try:
                page.close()
            except Exception as exc:
                _log.debug("page.close 실패 — %s", type(exc).__name__)

    _log.info("댓글 보강 완료 comments=%d label=%s", len(comments), label)
    return {"comments": comments, "comments_label": label, "comment_collection_mode": mode}
