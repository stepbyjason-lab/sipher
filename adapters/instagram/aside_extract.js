// R52b: Instagram aside extractor. Reads only the target post's page JSON
// (code === shortcode) and visible DOM without accessing cookies, tokens, or storage.
const target = __SIPHER_TARGET_JSON__;
let tab;
let result;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

try {
  tab = await openTab(target.url);
  const wantComments = Boolean(target.comments);

  const inspectScript = ({shortcode, wantComments, allowCommentDialog, clickComment}) => {
    const here = new URL(location.href);
    if (here.protocol !== 'https:' || !['instagram.com', 'www.instagram.com'].includes(here.host)) {
      return {status: 'redirect_rejected'};
    }
    if (/^\/(accounts\/login|login)(\/|$)/i.test(here.pathname)) {
      return {status: 'auth_required'};
    }
    if (/^\/(challenge|checkpoint)(\/|$)/i.test(here.pathname)) {
      return {status: 'account_warning'};
    }
    if (/^\/(captcha|verify)(\/|$)/i.test(here.pathname)) {
      return {status: 'captcha'};
    }
    const pathMatch = /^\/(p|reel|reels)\/([A-Za-z0-9_-]+)\/?$/.exec(here.pathname);
    if (!pathMatch || pathMatch[2] !== shortcode) {
      return {status: 'redirect_rejected'};
    }

    const visible = el => {
      if (!el || el.getClientRects().length === 0) return false;
      if (el.closest('[hidden], [aria-hidden="true"]')) return false;
      if (typeof getComputedStyle === 'function') {
        const st = getComputedStyle(el);
        if (st && (st.visibility === 'hidden' || st.display === 'none')) return false;
      }
      return true;
    };
    const text = el => visible(el) ? (el.innerText || '').trim() : '';

    if ([...document.querySelectorAll('input[type="password"]')].some(visible)) {
      return {status: 'auth_required'};
    }
    if ([...document.querySelectorAll('iframe[src*="captcha"]')].some(visible) ||
        [...document.querySelectorAll('iframe')].some(f => visible(f) && /captcha|challenge|turnstile/i.test(f.getAttribute('src') || f.src || ''))) {
      return {status: 'captcha'};
    }

    const isCommentDialog = (dialog, message) => {
      if (!allowCommentDialog) return false;
      if (dialog.querySelector('a[href*="/c/"], time[datetime], textarea[placeholder*="댓글"], textarea[aria-label*="댓글"], textarea[placeholder*="comment" i], textarea[aria-label*="comment" i]')) {
        return true;
      }
      return /(?:^|\n)\s*(?:댓글|comments)\s*(?:\n|$)/i.test(message);
    };

    const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"]')].filter(visible);
    let commentDialog = null;
    for (const dialog of dialogs) {
      if ([...dialog.querySelectorAll('input[type="password"]')].some(visible)) {
        return {status: 'auth_required'};
      }
      if ([...dialog.querySelectorAll('iframe[src*="captcha"]')].some(visible)) {
        return {status: 'captcha'};
      }
      const message = text(dialog);
      const hasCommentDom = Boolean(
        allowCommentDialog &&
        dialog.querySelector('a[href*="/c/"], time[datetime], textarea[placeholder*="댓글"], textarea[aria-label*="댓글"], textarea[placeholder*="comment" i], textarea[aria-label*="comment" i]')
      );
      if (hasCommentDom) {
        commentDialog = dialog;
        continue;
      }
      if (/captcha|verify.{0,20}human|보안 확인/i.test(message)) {
        return {status: 'captcha'};
      }
      if (/checkpoint|challenge|feedback.required|\bspam\b|too many requests|\b429\b|계정.{0,15}경고|차단|이용이 제한/i.test(message)) {
        return {status: 'account_warning'};
      }
      if (/log\s?in|sign\s?in|계속하려면 로그인|로그인하세요|로그인이 필요|가입하기|^로그인$/i.test(message)) {
        return {status: 'auth_required'};
      }
      if (isCommentDialog(dialog, message)) {
        commentDialog = dialog;
        continue;
      }
      return {status: 'access_restricted'};
    }

    const safeEpoch = raw => {
      if (typeof raw !== 'number' || !Number.isFinite(raw) || raw <= 0) return null;
      return raw > 1e12 ? Math.floor(raw / 1000) : Math.floor(raw);
    };
    const nonNegInt = raw => {
      if (typeof raw !== 'number' || !Number.isFinite(raw) || raw < 0) return null;
      return Math.trunc(raw);
    };
    const reservedPaths = new Set([
      'explore', 'reels', 'reel', 'p', 'accounts', 'direct', 'stories',
      'about', 'legal', 'privacy', 'terms', 'directory', 'challenge', 'checkpoint',
    ]);
    const normPath = rawHref => {
      if (!rawHref || typeof rawHref !== 'string') return '';
      try {
        return new URL(rawHref, location.href).pathname;
      } catch (_) {
        return rawHref.split('?')[0].split('#')[0];
      }
    };
    const parseHandle = href => {
      if (!href || typeof href !== 'string' || href.startsWith('#')) return null;
      let pathOnly = href.split('?')[0].split('#')[0];
      if (/^https?:\/\//i.test(href)) {
        try {
          const u = new URL(href);
          if (!['instagram.com', 'www.instagram.com'].includes(u.hostname.toLowerCase())) return null;
          pathOnly = u.pathname;
        } catch (_) {
          return null;
        }
      }
      const m = /^\/([A-Za-z0-9._]+)\/?$/.exec(pathOnly);
      if (!m || reservedPaths.has(m[1].toLowerCase())) return null;
      return m[1];
    };

    const bestByArea = (items, urlKey = 'url') => {
      let best = null;
      let bestScore = -1;
      for (const item of items || []) {
        const u = item && typeof item[urlKey] === 'string' ? item[urlKey].trim() : '';
        if (!u) continue;
        const area = (Number(item.width) || 0) * (Number(item.height) || 0);
        if (area > bestScore) {
          bestScore = area;
          best = u;
        }
      }
      return best;
    };

    const parseDashManifest = xmlText => {
      if (typeof xmlText !== 'string' || !xmlText.trim() || typeof DOMParser !== 'function') {
        return {dashVideoUrl: null, dashAudioUrl: null};
      }
      try {
        const doc = new DOMParser().parseFromString(xmlText, 'application/xml');
        if (!doc || doc.querySelector('parsererror')) {
          return {dashVideoUrl: null, dashAudioUrl: null};
        }
        let dashVideoUrl = null;
        let bestVideoScore = -1;
        let bestVideoBw = -1;
        let dashAudioUrl = null;
        let bestAudioBw = -1;

        for (const aset of [...doc.querySelectorAll('AdaptationSet')]) {
          const asetType = (aset.getAttribute('contentType') || '').toLowerCase();
          for (const rep of [...aset.querySelectorAll('Representation')]) {
            const baseEl = rep.querySelector('BaseURL');
            const baseUrl = baseEl ? (baseEl.textContent || '').trim() : '';
            if (!baseUrl) continue;
            const mime = (rep.getAttribute('mimeType') || '').toLowerCase();
            const isAudio = asetType === 'audio' || mime.startsWith('audio/');
            const isVideo = asetType === 'video' || mime.startsWith('video/');
            const bw = Number(rep.getAttribute('bandwidth')) || 0;
            if (isAudio) {
              if (bw >= bestAudioBw) {
                bestAudioBw = bw;
                dashAudioUrl = baseUrl;
              }
            } else if (isVideo) {
              const area = (Number(rep.getAttribute('width')) || 0) * (Number(rep.getAttribute('height')) || 0);
              if (area > bestVideoScore || (area === bestVideoScore && bw > bestVideoBw)) {
                bestVideoScore = area;
                bestVideoBw = bw;
                dashVideoUrl = baseUrl;
              }
            }
          }
        }
        return {dashVideoUrl, dashAudioUrl};
      } catch (_) {
        return {dashVideoUrl: null, dashAudioUrl: null};
      }
    };

    const mediaEntryFromNode = node => {
      if (!node || typeof node !== 'object') return null;
      const hasVideoFields =
        node.media_type === 2 ||
        (Array.isArray(node.video_versions) && node.video_versions.length > 0) ||
        (typeof node.video_dash_manifest === 'string' && node.video_dash_manifest.length > 0);
      if (hasVideoFields) {
        const progUrl = bestByArea(node.video_versions);
        const {dashVideoUrl, dashAudioUrl} = parseDashManifest(node.video_dash_manifest);
        if (!progUrl && !dashVideoUrl) return null;
        return {
          kind: 'video',
          url: progUrl || null,
          dash_video_url: dashVideoUrl || null,
          dash_audio_url: dashAudioUrl || null,
          has_audio: typeof node.has_audio === 'boolean' ? node.has_audio : null,
        };
      }
      const imgUrl = bestByArea(node.image_versions2 && node.image_versions2.candidates);
      if (!imgUrl) return null;
      return {kind: 'image', url: imgUrl};
    };

    const extractFromPageJson = () => {
      const scripts = [...document.querySelectorAll('script[type="application/json"]')];
      const targetItems = [];
      const commentNodes = [];
      const seen = typeof WeakSet === 'function' ? new WeakSet() : new Set();

      const walk = (node, depth) => {
        if (!node || typeof node !== 'object' || depth > 50) return;
        if (seen.has(node)) return;
        seen.add(node);

        if (!Array.isArray(node)) {
          const isTarget = node.code === shortcode || node.shortcode === shortcode;
          const looksMedia =
            'media_type' in node ||
            'video_versions' in node ||
            'image_versions2' in node ||
            'video_dash_manifest' in node ||
            'carousel_media' in node ||
            'caption' in node;
          if (isTarget && looksMedia) {
            targetItems.push(node);
          }
          for (const k of Object.keys(node)) {
            if (/^(?:comments_connection|comments__connection|edge_media_to_comment|edge_media_to_parent_comment)$/i.test(k)) {
              const conn = node[k];
              if (conn && Array.isArray(conn.edges)) {
                for (const edge of conn.edges) {
                  if (edge && edge.node && typeof edge.node === 'object') {
                    commentNodes.push(edge.node);
                  }
                }
              }
            }
          }
        }
        for (const k of Object.keys(node)) {
          walk(node[k], depth + 1);
        }
      };

      for (const s of scripts) {
        const raw = s.textContent || '';
        if (!raw) continue;
        if (!raw.includes(shortcode) && !raw.includes('comments_connection') && !raw.includes('comments__connection') && !raw.includes('edge_media_to_')) {
          continue;
        }
        try {
          walk(JSON.parse(raw), 0);
        } catch (_) {}
      }

      if (!targetItems.length) {
        return {found: false, commentNodes};
      }

      let bodyText = null;
      let author = null;
      let postId = null;
      let takenAt = null;
      let likeCount = null;
      let commentCount = null;
      const scoreMediaItem = it => {
        if (!it || typeof it !== 'object') return 0;
        if (
          Array.isArray(it.carousel_media) &&
          it.carousel_media.length > 0 &&
          it.carousel_media.every(s => mediaEntryFromNode(s) !== null)
        ) {
          return 4;
        }
        if (typeof it.video_dash_manifest === 'string' && it.video_dash_manifest.trim().length > 0) {
          const {dashVideoUrl} = parseDashManifest(it.video_dash_manifest);
          if (dashVideoUrl || bestByArea(it.video_versions)) return 3;
        }
        if (bestByArea(it.video_versions)) return 2;
        if (bestByArea(it.image_versions2 && it.image_versions2.candidates)) return 1;
        return 0;
      };

      let mediaItem = null;
      let bestMediaScore = -1;
      let previewComments = [];

      for (const it of targetItems) {
        if (it.caption && typeof it.caption.text === 'string') {
          if (bodyText === null || it.caption.text.length > bodyText.length) {
            bodyText = it.caption.text;
          }
        }
        if (!author) {
          const cand = (it.user && it.user.username) || (it.owner && it.owner.username);
          if (typeof cand === 'string' && cand.trim()) author = cand.trim();
        }
        if (!postId) {
          if (it.pk !== undefined && it.pk !== null) postId = String(it.pk);
          else if (it.id !== undefined && it.id !== null) postId = String(it.id).split('_')[0];
        }
        if (takenAt === null) takenAt = safeEpoch(it.taken_at);
        if (likeCount === null) likeCount = nonNegInt(it.like_count);
        if (commentCount === null) commentCount = nonNegInt(it.comment_count);
        if (Array.isArray(it.preview_comments) && it.preview_comments.length && !previewComments.length) {
          previewComments = it.preview_comments;
        }
        const mediaScore = scoreMediaItem(it);
        if (!mediaItem || mediaScore > bestMediaScore) {
          mediaItem = it;
          bestMediaScore = mediaScore;
        }
      }

      let mediaType = 'unknown';
      let media = [];
      if (mediaItem && Array.isArray(mediaItem.carousel_media) && mediaItem.carousel_media.length > 0) {
        const slides = [];
        let complete = true;
        for (const slide of mediaItem.carousel_media) {
          const entry = mediaEntryFromNode(slide);
          if (!entry) {
            complete = false;
            break;
          }
          slides.push(entry);
        }
        if (complete && slides.length === mediaItem.carousel_media.length) {
          mediaType = 'carousel';
          media = slides;
        }
      } else if (mediaItem) {
        const entry = mediaEntryFromNode(mediaItem);
        if (entry) {
          mediaType = entry.kind === 'video' ? 'video' : 'photo';
          media = [entry];
        }
      }

      const rawComments = commentCount === 0 ? [] : [...previewComments, ...commentNodes];
      const jsonComments = rawComments
        .filter(n => n && typeof n.text === 'string' && n.text.trim() && !n.is_covered && !n.parent_comment_id && (!postId || n.media_id == null || String(n.media_id) === postId))
        .map(n => ({
          id: n.pk != null ? String(n.pk) : (n.id != null ? String(n.id) : null),
          author: ((n.user && n.user.username) || (n.owner && n.owner.username) || null),
          text: n.text.trim(),
          likes_count: nonNegInt(n.comment_like_count ?? n.like_count),
          created_at: safeEpoch(n.created_at ?? n.created_at_utc),
        }));

      return {
        found: true,
        body_text: bodyText !== null ? bodyText : '',
        author,
        post_id: postId,
        taken_at: takenAt,
        like_count: likeCount,
        comment_count: commentCount,
        media_type: mediaType,
        media,
        jsonComments,
      };
    };

    const jsonData = extractFromPageJson();

    const extractCommentFromDom = scope => {
      if (!scope) return null;
      const article = scope.tagName === 'ARTICLE' ? scope : [...document.querySelectorAll('article')].find(visible);
      if (article) {
        const body = article.querySelector('h1');
        const rows = [...article.querySelectorAll('ul li')].filter(visible);
        const captionIndex = body ? rows.findIndex(row => row.contains(body)) : -1;
        const firstRow = captionIndex >= 0 ? rows[captionIndex + 1] : null;
        if (firstRow) {
          const firstAuthor = firstRow.querySelector('h3 a[href]');
          const firstText = firstRow.querySelector('span');
          const aTxt = text(firstAuthor);
          const cTxt = text(firstText);
          if (aTxt && cTxt) {
            return {id: null, author: aTxt, text: cTxt, likes_count: null, created_at: null};
          }
        }
      }

      const separatorNoise = /^[•·.,\-–—|/\\]+$/;
      const relTimeToken = String.raw`\d+\s*(?:초|분|시간|일|주|개월|년|[smhdwy])`;
      const relTimeRe = new RegExp(`^${relTimeToken}$`, 'i');
      const uiNoise = new RegExp(
        `^(?:[•·.,\\-–—|/\\\\]|${relTimeToken}|답글\\s*달기|답글|reply|답글\\s*\\d+\\s*개\\s*모두\\s*보기|view\\s+all\\s+\\d+\\s+replies|좋아요\\s*[\\d,]+\\s*개?|[\\d,]+\\s*likes?|수정됨|edited|번역\\s*보기|see\\s+translation|숨겨진\\s*댓글\\s*보기|\\u00a0|\\s)*$`,
        'i',
      );
      const imgNoiseRe = /^(?:프로필 사진|profile picture|인증됨|verified|좋아요|like|답글|reply|공유|share|저장|save|닫기|close|이모지|emoji|더 보기|more)$/i;

      const rowToComment = (matchedRow, commentId, {hasCommentLink = false} = {}) => {
        const rowTxt = text(matchedRow);
        if (!rowTxt || /숨겨진 댓글 보기|이 댓글은 오해의 소지가/i.test(rowTxt)) return null;
        if (!hasCommentLink) {
          const bodyCandidate = (jsonData.found && typeof jsonData.body_text === 'string' ? jsonData.body_text : '').trim();
          const bodySnippet = bodyCandidate.slice(0, 40);
          if (bodySnippet && rowTxt.includes(bodySnippet)) return null;
        }

        const userLink = [...matchedRow.querySelectorAll('a[href]')].find(a => visible(a) && parseHandle(a.getAttribute('href')));
        const author = userLink ? (parseHandle(userLink.getAttribute('href')) || text(userLink)) : null;
        if (!author) return null;
        const userText = text(userLink);
        const timeEl = matchedRow.querySelector('time[datetime]');
        const timeTxt = timeEl ? text(timeEl) : '';
        const dtRaw = timeEl ? Date.parse(timeEl.getAttribute('datetime')) : NaN;
        const createdAt = Number.isFinite(dtRaw) && dtRaw > 0 ? Math.floor(dtRaw / 1000) : null;

        let likesCount = null;
        let commentText = null;
        const spans = [...matchedRow.querySelectorAll('span[dir="auto"], div[dir="auto"], span')].filter(visible);
        for (const sp of spans) {
          const st = text(sp);
          if (!st) continue;
          const lm = /^좋아요\s*([\d,]+)\s*개?$/i.exec(st) || /^([\d,]+)\s*likes?$/i.exec(st);
          if (lm) {
            likesCount = Number(lm[1].replace(/,/g, ''));
            continue;
          }
          if (sp.closest('a[href], button, [role="button"], time')) continue;
          if (sp.querySelector && sp.querySelector('a[href], time, button, [role="button"]')) continue;
          if (st === author) continue;
          if (userText && st === userText) continue;
          if (timeTxt && st === timeTxt) continue;
          if (separatorNoise.test(st) || relTimeRe.test(st) || uiNoise.test(st)) continue;
          const sameChild = [...(sp.children || [])].some(ch => visible(ch) && text(ch) === st);
          if (sameChild) continue;
          commentText = st;
          break;
        }
        if (!commentText) {
          for (const img of [...matchedRow.querySelectorAll('img[alt]')].filter(visible)) {
            if (img.closest('a[href], button, [role="button"], time')) continue;
            const alt = (img.getAttribute('alt') || '').trim();
            if (!alt || imgNoiseRe.test(alt) || /님의 프로필 사진$/i.test(alt)) continue;
            if (separatorNoise.test(alt) || relTimeRe.test(alt) || uiNoise.test(alt)) continue;
            commentText = alt;
            break;
          }
        }
        if (!commentText) return null;
        return {id: commentId, author, text: commentText, likes_count: likesCount, created_at: createdAt};
      };

      const findSingleRow = (startNode, maxDepth, stopCheck) => {
        let row = startNode;
        let tallCandidate = null;
        let stoppedBySibling = false;
        for (let i = 0; i < maxDepth && row && row !== scope; i++) {
          if (row.querySelector('h1')) break;
          if (stopCheck(row)) {
            stoppedBySibling = true;
            break;
          }
          if (visible(row)) {
            let tooTall = false;
            if (typeof row.getBoundingClientRect === 'function') {
              const rect = row.getBoundingClientRect();
              if (rect && rect.height && rect.height > 480) tooTall = true;
            }
            const userLink = [...row.querySelectorAll('a[href]')].find(a => visible(a) && parseHandle(a.getAttribute('href')));
            if (userLink) {
              if (!tooTall) return row;
              if (!tallCandidate) tallCandidate = row;
            }
          }
          row = row.parentElement;
        }
        return stoppedBySibling && tallCandidate ? tallCandidate : null;
      };

      // Pass 1: a[href*="/c/"] links first, then general time[datetime] anchors.
      const cAnchors = [...scope.querySelectorAll('a[href*="/c/"]')].filter(visible);
      const seenAnchors = new Set(cAnchors);
      const timeAnchors = [...scope.querySelectorAll('time[datetime]')].filter(
        el => visible(el) && !seenAnchors.has(el) && !(el.closest && el.closest('a[href*="/c/"]')),
      );
      const anchors = [...cAnchors, ...timeAnchors];
      const escapedCode = shortcode.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const postHrefRe = new RegExp(`^\\/(?:[A-Za-z0-9._]+\\/)?(?:p|reel|reels)\\/${escapedCode}\\/?$`);
      const commentHrefRe = /^(?:\/[A-Za-z0-9._]+)?\/(?:p|reel|reels)\/([A-Za-z0-9_-]+)\/c\/([0-9]+)/;
      const seenRows = new Set();
      for (const anc of anchors) {
        const linkEl = anc.tagName === 'A' ? anc : anc.closest('a[href]');
        const rawHref = linkEl ? (linkEl.getAttribute('href') || '') : '';
        const hrefPath = normPath(rawHref);
        if (hrefPath && postHrefRe.test(hrefPath)) {
          continue;
        }
        let commentId = null;
        if (rawHref.includes('/c/')) {
          const cm = commentHrefRe.exec(hrefPath);
          if (cm) {
            if (cm[1] !== shortcode) continue;
            commentId = cm[2];
          }
        }
        const matchedRow = findSingleRow(
          anc.closest('li') || anc.parentElement,
          16,
          r => r.querySelectorAll('a[href*="/c/"]').length > 1 || r.querySelectorAll('time[datetime]').length > 1,
        );
        if (!matchedRow || seenRows.has(matchedRow)) continue;
        seenRows.add(matchedRow);
        const hasCommentLink = rawHref.includes('/c/') || Boolean(matchedRow.querySelector('a[href*="/c/"]'));
        const parsed = rowToComment(matchedRow, commentId, {hasCommentLink});
        if (parsed) return parsed;
      }

      // Pass 2: reply-button anchor fallback for reel comment modals without /c/ links or time[datetime].
      // If the first reply button fails to yield a comment, stop rather than promoting the 2nd comment.
      const replyBtnRe = /^(?:답글\s*달기|답글|reply)$/i;
      const isReplyBtn = b => visible(b) && replyBtnRe.test((b.innerText || '').replace(/\s+/g, ' ').trim());
      const replyBtns = [...scope.querySelectorAll('button, [role="button"]')].filter(isReplyBtn);
      for (let idx = 0; idx < replyBtns.length; idx++) {
        const matchedRow = findSingleRow(
          replyBtns[idx].parentElement,
          16,
          r => [...r.querySelectorAll('button, [role="button"]')].filter(isReplyBtn).length > 1,
        );
        if (matchedRow && !seenRows.has(matchedRow)) {
          seenRows.add(matchedRow);
          const parsed = rowToComment(matchedRow, null, {hasCommentLink: false});
          if (parsed) return parsed;
        }
        if (idx === 0) break;
      }
      return null;
    };

    const hasEmptyCommentsDom = scope => {
      if (!scope) return false;
      for (const el of scope.querySelectorAll('span, div, p')) {
        if (!visible(el)) continue;
        const t = text(el);
        if (/^(?:아직 댓글이 없습니다[.!]?|첫 댓글을 남겨보세요[.!]?|no comments yet[.!]?|be the first to comment[.!]?)$/i.test(t)) {
          return true;
        }
      }
      return false;
    };

    const article = [...document.querySelectorAll('article')].find(visible);
    const main = [...document.querySelectorAll('main, [role="main"]')].find(visible);
    const domScope = commentDialog || article || main || document.body;

    // Fallback DOM metadata (only used when JSON lacks the target item).
    let domBody = null;
    let domAuthor = null;
    let domTakenAt = null;
    if (!jsonData.found) {
      if (article) {
        const h1 = article.querySelector('h1');
        if (visible(h1)) domBody = text(h1);
        const ownerNode = article.querySelector('header a[href]');
        domAuthor = text(ownerNode) || parseHandle(ownerNode && ownerNode.getAttribute('href'));
        const timeEl = article.querySelector('time[datetime]');
        const parsed = visible(timeEl) ? Date.parse(timeEl.getAttribute('datetime')) : NaN;
        domTakenAt = Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed / 1000) : null;
      } else if (main) {
        const ownerLink = [...main.querySelectorAll('a[href]')].find(a => visible(a) && parseHandle(a.getAttribute('href')));
        domAuthor = ownerLink ? (text(ownerLink) || parseHandle(ownerLink.getAttribute('href'))) : null;
        const postTimeLink = main.querySelector(`a[href*="/${shortcode}/"] time[datetime]`);
        const fallbackTime = postTimeLink || [...main.querySelectorAll('time[datetime]')].find(t => visible(t) && !(t.closest('a[href]') && (t.closest('a[href]').getAttribute('href') || '').includes('/c/')));
        const parsed = fallbackTime && visible(fallbackTime) ? Date.parse(fallbackTime.getAttribute('datetime')) : NaN;
        domTakenAt = Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed / 1000) : null;
        for (const sp of main.querySelectorAll('h1, span[dir="auto"], div[dir="auto"]')) {
          if (!visible(sp) || sp.closest('nav, [role="navigation"], a[href], button, [role="button"]')) continue;
          const st = text(sp);
          if (!st || st === domAuthor) continue;
          domBody = st;
          break;
        }
      }
    }

    const hasContainer = Boolean(article || main);
    const domRendered = Boolean(
      (article && text(article)) ||
      (main && text(main)) ||
      (!hasContainer && !document.querySelector('[role="progressbar"]') && document.body && (document.body.innerText || '').trim())
    );
    const pageHasRender = jsonData.found || Boolean(article && domBody !== null) || Boolean(main && domBody !== null);
    if (!pageHasRender) {
      const bodySample = (document.body ? document.body.innerText || '' : '').trim().slice(0, 4000);
      if (/checkpoint|feedback_required|too many requests|\b429\b|계정.{0,15}경고|이용이 제한/i.test(bodySample)) {
        return {status: 'account_warning'};
      }
      if (/captcha|verify.{0,20}human|보안 확인/i.test(bodySample)) {
        return {status: 'captcha'};
      }
      if (/페이지를 사용할 수 없|sorry, this page isn't available|video is unavailable|post is unavailable|게시물을 찾을 수 없/i.test(bodySample)) {
        return {status: 'not_found'};
      }
      if (/log\s?in to continue|계속하려면 로그인|로그인하세요/i.test(bodySample) || [...document.querySelectorAll('a[href*="/accounts/login"]')].some(visible)) {
        return {status: 'auth_required'};
      }
      return {status: 'data_unavailable'};
    }

    const bodyText = jsonData.found ? jsonData.body_text : domBody;
    const author = jsonData.found ? (jsonData.author || domAuthor) : domAuthor;
    const takenAt = jsonData.found ? (jsonData.taken_at || domTakenAt) : domTakenAt;

    let firstComment = null;
    let commentsState = 'unavailable';
    if (wantComments) {
      const domComment = extractCommentFromDom(domScope);
      const jsonList = jsonData.jsonComments || [];
      if (domComment) {
        const matched = jsonList.find(jc => (domComment.id && jc.id === domComment.id) || (jc.text === domComment.text && (!domComment.author || jc.author === domComment.author)));
        firstComment = matched ? {
          id: matched.id || domComment.id,
          author: domComment.author || matched.author,
          text: domComment.text,
          likes_count: domComment.likes_count !== null ? domComment.likes_count : matched.likes_count,
          created_at: domComment.created_at !== null ? domComment.created_at : matched.created_at,
        } : domComment;
        commentsState = 'visible';
      } else if (jsonList.length > 0) {
        firstComment = jsonList[0];
        commentsState = 'visible';
      } else if (jsonData.comment_count === 0 || hasEmptyCommentsDom(domScope)) {
        commentsState = 'empty';
      }
    }

    let clickedComment = false;
    if (clickComment && wantComments && domRendered && !firstComment && commentsState === 'unavailable') {
      const forbidden = /좋아요|like|팔로우|follow|공유|share|저장|save|로그인|log\s?in|가입|sign\s?up|신고|report|차단|block/i;
      const candidates = [];
      for (const el of document.querySelectorAll('button, [role="button"]')) {
        if (!visible(el)) continue;
        if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
        if (el.closest('a[href], [role="link"], input, textarea, [contenteditable], video, form, nav, [role="navigation"]')) continue;
        if (el.querySelector('a[href], video, input, textarea, form')) continue;
        const aria = (el.getAttribute('aria-label') || '').trim();
        const title = (el.getAttribute('title') || '').trim();
        const svgEl = el.querySelector('svg[aria-label]');
        const svgAria = svgEl ? (svgEl.getAttribute('aria-label') || '').trim() : '';
        const btnText = (el.innerText || '').replace(/\s+/g, ' ').trim();
        if (forbidden.test(`${aria} ${title} ${svgAria} ${btnText}`)) continue;
        if (![aria, title, svgAria].some(lbl => /^(?:댓글|comment|comments)$/i.test(lbl))) continue;
        let inViewport = false;
        if (typeof el.getBoundingClientRect === 'function') {
          const r = el.getBoundingClientRect();
          const vh = typeof window !== 'undefined' && window.innerHeight ? window.innerHeight : 900;
          if (r && r.bottom > 0 && r.top < vh && r.width > 0 && r.height > 0) inViewport = true;
        }
        candidates.push({el, inViewport});
      }
      const picked = candidates.find(c => c.inViewport) || candidates[0];
      if (picked) {
        picked.el.click();
        clickedComment = true;
      }
    }

    return {
      status: 'ok',
      shortcode,
      body_text: bodyText,
      author: author || null,
      post_id: jsonData.found ? jsonData.post_id : null,
      taken_at: takenAt,
      like_count: jsonData.found ? jsonData.like_count : null,
      comment_count: jsonData.found ? jsonData.comment_count : null,
      media_type: jsonData.found ? jsonData.media_type : 'unknown',
      media: jsonData.found ? jsonData.media : [],
      comments_state: commentsState,
      first_comment: firstComment,
      clicked_comment: clickedComment,
      dom_ready: domRendered,
    };
  };

  // Bounded initial poll: catches warnings immediately and waits for React DOM / streamed
  // comment scripts before settling. Click comment button at most once after DOM is ready.
  let snapshot = null;
  for (let attempt = 0; attempt < 12; attempt++) {
    snapshot = await tab.evaluate(inspectScript, {
      shortcode: target.shortcode,
      wantComments,
      allowCommentDialog: false,
      clickComment: wantComments && attempt >= 2,
    });
    if (!snapshot) break;
    if (snapshot.status !== 'ok' && snapshot.status !== 'data_unavailable') break;
    if (
      snapshot.status === 'ok' &&
      snapshot.dom_ready &&
      (!wantComments || snapshot.comments_state !== 'unavailable' || snapshot.clicked_comment)
    ) {
      break;
    }
    if (attempt < 11) await sleep(300);
  }

  if (snapshot && snapshot.status === 'ok' && snapshot.clicked_comment) {
    for (let attempt = 0; attempt < 20; attempt++) {
      await sleep(300);
      snapshot = await tab.evaluate(inspectScript, {
        shortcode: target.shortcode,
        wantComments: true,
        allowCommentDialog: true,
        clickComment: false,
      });
      if (!snapshot || snapshot.status !== 'ok' || snapshot.comments_state !== 'unavailable') {
        break;
      }
    }
  }

  if (snapshot && snapshot.status === 'ok') {
    delete snapshot.clicked_comment;
    delete snapshot.dom_ready;
  }
  result = snapshot || {status: 'data_unavailable'};
} catch (_) {
  result = {status: 'data_unavailable'};
} finally {
  if (tab) {
    try {
      await closeTab(tab);
    } catch (_) {
      if (!result) result = {status: 'cleanup_failed'};
      result.cleanup_failed = true;
    }
  }
}
console.log('SIPHER_INSTAGRAM_ASIDE:' + JSON.stringify(result));
