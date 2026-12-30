// R52c: Facebook aside extractor. 대상 글 하나의 페이지 JSON과 보이는 화면만 읽는다.
// 쿠키·토큰·저장소는 읽지 않고, 누르는 것은 사진 뷰어의 「다음 사진」뿐이다.
const target = __SIPHER_TARGET_JSON__;
const nap = ms => new Promise(resolve => setTimeout(resolve, ms));
const pick = ([min, max]) => Math.round(min + Math.random() * (max - min));
const started = Date.now();
const dwell = [];
let tab;
let result;

const readPage = ({mode, quick, comments, previous}) => {
  const here = new URL(location.href);
  if (here.protocol !== 'https:' || !/(^|\.)facebook\.com$/.test(here.hostname)) return {status: 'redirect_rejected'};
  if (/^\/(login|recover)(\/|\.php|$)/i.test(here.pathname)) return {status: 'auth_required'};
  if (/^\/(checkpoint|two_step_verification|two_factor)(\/|$)/i.test(here.pathname)) return {status: 'account_warning'};

  const visible = el => Boolean(el) && el.getClientRects().length > 0;
  const all = (sel, root = document) => [...root.querySelectorAll(sel)];
  if (all('iframe').some(f => visible(f) && /captcha|challenge|turnstile/i.test(f.src || ''))) return {status: 'captcha'};
  if (all('input[type="password"], input[name="pass"]').some(visible)) return {status: 'auth_required'};
  const loginBtnRe = /^(?:Facebook에\s*로그인|Log\s+in\s+to\s+Facebook)$/i;
  if (all('[role="button"], button, a[role="button"]').some(b => visible(b) && (loginBtnRe.test((b.getAttribute && b.getAttribute('aria-label')) || '') || loginBtnRe.test((b.innerText || '').trim())))) {
    return {status: 'auth_required'};
  }
  if (quick) return {status: 'ok'};

  const signal = text => {
    if (/captcha|보안 문자|보안 확인|confirm (?:that )?you(?:'|’)re human|로봇이 아님/i.test(text)) return 'captcha';
    if (/계정.{0,20}(?:잠겼|잠겨|정지|경고|제한)|비정상적인 활동|본인 확인|account.{0,30}(?:locked|suspended|restricted)|confirm your identity|unusual activity/i.test(text)) return 'account_warning';
    if (/일시적으로 차단|기능을 사용할 수 없|너무 빨리|temporarily blocked|can(?:'|’)t use this feature|going too fast/i.test(text)) return 'access_restricted';
    if (/콘텐츠를 (?:이용할|사용할|볼) 수 없|페이지를 사용할 수 없|content isn(?:'|’)t available|page isn(?:'|’)t available/i.test(text)) return 'not_found';
    if (/Facebook에서 더 많은 콘텐츠 보기|Facebook에 로그인|로그인해야|로그인하여|계속하려면 로그인|See more on Facebook|log in to (?:continue|facebook)|you must log in/i.test(text)) return 'auth_required';
    return null;
  };
  const blocked = bodyText => {
    const snippet = (bodyText || '').trim().split('\n')[0].slice(0, 30);
    for (const box of all('[role="alertdialog"], [role="dialog"]')) {
      if (!visible(box)) continue;
      if (box.querySelector && box.querySelector('[role="article"]')) continue;
      const text = (box.innerText || '').trim();
      // 글 자체를 담은 창은 글 내용이므로 경고문으로 보지 않는다.
      if (text.length > 1500 || (snippet && text.includes(snippet))) continue;
      const kind = signal(text);
      if (kind) return kind;
    }
    return null;
  };

  if (mode === 'viewer') {
    const img = all('img[data-visualcompletion="media-vc-image"]').find(visible);
    const kind = blocked('');
    if (kind) return {status: kind};
    const next = all('[aria-label="다음 사진"], [aria-label="Next photo"]').find(visible);
    const id = here.searchParams.get('fbid') || (/(\d{8,})\/?$/.exec(here.pathname) || [])[1] || null;
    // 사진과 영상이 섞인 묶음: 영상 차례에서는 주소 없이 넘어간다.
    if (!img && id && all('video').some(visible)) return {status: 'ok', id, url: null, video: true, page_url: here.href, has_next: Boolean(next)};
    // 주소만 바뀌고 이미지는 아직 앞 사진이면 덜 바뀐 화면이다.
    if (!img || !img.complete || !img.naturalWidth || (img.currentSrc || img.src) === previous) {
      return {status: signal((document.body && document.body.innerText || '').slice(0, 4000)) || 'data_unavailable'};
    }
    return {
      status: 'ok', id, url: img.currentSrc || img.src,
      width: img.naturalWidth, height: img.naturalHeight, page_url: here.href, has_next: Boolean(next),
    };
  }

  // --- 페이지 JSON ---
  const ids = new Set();
  const addId = value => {
    const m = /(?:^|\.)(\d{8,}|pfbid\w+)$/.exec(String(value ?? ''));
    if (m) ids.add(m[1]);
  };
  const isPhoto = /^\/photo(\.php)?\/?$/.test(here.pathname);
  if (isPhoto) {
    addId(here.searchParams.get('fbid'));
  } else {
    here.pathname.split('/').forEach(addId);
    for (const key of ['story_fbid', 'v', 'multi_permalinks']) addId(here.searchParams.get(key));
  }

  const stories = [];
  const focused = new Map();
  const videos = new Map();
  const dash = new Map();
  const photos = new Map();
  const roots = [];
  const photoOf = node => {
    if (!photos.has(node.id)) photos.set(node.id, {url: null, width: 0, height: 0, need: 0});
    const best = photos.get(node.id);
    for (const value of Object.values(node)) {
      if (!value || typeof value !== 'object' || !(value.width > 0)) continue;
      if (typeof value.uri === 'string') {
        if (value.width > best.width) Object.assign(best, {url: value.uri, width: value.width, height: value.height || 0});
      }
      best.need = Math.max(best.need, value.width);
    }
  };
  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 90) return;
    if (!Array.isArray(node)) {
      const params = node.initialRouteInfo && node.initialRouteInfo.route && node.initialRouteInfo.route.params;
      if (params && !isPhoto) for (const key of ['story_id', 'story_fbid', 'story_token', 'video_id', 'v']) addId(params[key]);
      if (node.node_v2 && node.node_v2.post_id) focused.set(node.node_v2.post_id, node.node_v2);
      if (node.post_id || Array.isArray(node.attachments)) stories.push(node);
      if (node.id && node.__typename === 'Photo') photoOf(node);
      if (node.id && node.videoDeliveryResponseFragment) videos.set(node.id, node);
      if (node.video_id && Array.isArray(node.representations)) dash.set(node.video_id, node.representations);
      if (node.video && node.video.id && node.feedback) roots.push(node);
    }
    for (const value of Object.values(node)) walk(value, depth + 1);
  };
  for (const script of all('script[type="application/json"]')) {
    const raw = script.textContent || '';
    if (!/post_id|attachments|videoDelivery|video_id|"Photo"|initialRouteInfo|total_comment_count/.test(raw)) continue;
    try { walk(JSON.parse(raw), 0); } catch (_) {}
  }

  const mediaOf = att => (att && att.styles && att.styles.attachment && att.styles.attachment.media) || (att && att.media) || null;
  const hasMedia = (story, id) => (Array.isArray(story.attachments) ? story.attachments : []).some(att => {
    const media = mediaOf(att);
    return Boolean(media && media.id && media.id === id);
  });
  const byLink = story =>
    [story.permalink_url, story.wwwURL, story.url].some(u => typeof u === 'string' && [...ids].some(id => id.startsWith('pfbid') && u.includes(id)));
  const matches = story =>
    ids.has(story.post_id) || byLink(story) ||
    [...ids].some(id => hasMedia(story, id));
  // pfbid 주소로 찾은 글은 숫자 id도 대상에 넣는다. 본문·반응·댓글 조각은 숫자 id로만 이어져 있다.
  stories.filter(byLink).forEach(story => addId(story.post_id));
  let found = stories.filter(matches);
  if (!found.length && !isPhoto && focused.size === 1) {
    // 주소의 pfbid와 데이터의 pfbid가 다르게 적힌 글: 페이지가 연 글이 하나뿐일 때만 그 글로 본다.
    ids.add([...focused.keys()][0]);
    found = stories.filter(matches);
  }

  const textOf = story => (story.message && typeof story.message.text === 'string' ? story.message.text : null);
  const nameOf = list => {
    for (const story of list) {
      const actor = Array.isArray(story.actors) && story.actors[0];
      if (actor && actor.name) return actor.name;
    }
    return null;
  };
  const longest = list => list.map(textOf).filter(t => t !== null).sort((a, b) => b.length - a.length)[0] ?? null;

  const entry = media => {
    if (media.__typename === 'Video' || videos.has(media.id)) {
      const node = videos.get(media.id) || {};
      const delivery = (node.videoDeliveryResponseFragment || {}).videoDeliveryResponseResult || {};
      const progressive = (delivery.progressive_urls || []).filter(p => p && p.progressive_url);
      const hd = progressive.find(p => p.metadata && p.metadata.quality === 'HD') || progressive[0];
      let bestVideo = null;
      let bestAudio = null;
      for (const rep of dash.get(media.id) || []) {
        if (!rep || !rep.base_url) continue;
        const rank = (rep.width || 0) * (rep.height || 0) * 1e3 + (rep.bandwidth || 0) / 1e6;
        if (/^audio/.test(rep.mime_type || '')) {
          if (!bestAudio || (rep.bandwidth || 0) > (bestAudio.bandwidth || 0)) bestAudio = rep;
        } else if (!bestVideo || rank > bestVideo.rank) bestVideo = {rank, base_url: rep.base_url};
      }
      return {
        kind: 'video', id: media.id, url: hd ? hd.progressive_url : null,
        dash_video_url: bestVideo ? bestVideo.base_url : null, dash_audio_url: bestAudio ? bestAudio.base_url : null,
        has_audio: node.audio_availability === 'AVAILABLE' ? true : node.audio_availability === 'UNAVAILABLE' ? false : null,
      };
    }
    if (media.__typename !== 'Photo') return null;
    const best = photos.get(media.id) || {url: null, width: 0, need: 1};
    // viewer_image는 원본 크기만 알려 줄 때가 있다. 그보다 작은 주소는 썸네일이라 쓰지 않는다.
    const full = Boolean(best.url) && best.width >= best.need;
    return {kind: 'image', id: media.id, url: full ? best.url : null, page_url: media.url || null};
  };
  const mediaList = list => {
    let best = {declared: 0, items: []};
    const postId = (list.find(story => /^\d+$/.test(story.post_id || '')) || {}).post_id;
    // 데이터의 사진 주소는 작성자 앨범(set=a.)이라 넘기면 다른 글로 간다. 여러 장 글은 화면처럼 글의 묶음(set=pcb.)으로 연다.
    const inPost = media => (postId ? `https://www.facebook.com/photo/?fbid=${media.id}&set=pcb.${postId}` : null);
    for (const story of list) {
      const items = [];
      let declared = 0;
      const push = (media, pageUrl) => {
        const item = media && media.id ? entry(media) : null;
        if (!item || items.some(x => x.id === item.id)) return false;
        if (item.kind === 'image' && !item.page_url) item.page_url = pageUrl || null;
        items.push(item);
        return true;
      };
      for (const att of Array.isArray(story.attachments) ? story.attachments : []) {
        const inner = (att && att.styles && att.styles.attachment) || {};
        const subs = Object.values(inner).concat(Object.values(att || {}))
          .filter(v => v && typeof v === 'object' && Array.isArray(v.nodes) && v.nodes.some(n => n && n.media));
        if (subs.length) {
          const widest = subs.sort((a, b) => b.nodes.length - a.nodes.length)[0];
          widest.nodes.forEach(n => push(n.media && {...n.media, url: inPost(n.media)}));
          declared += Math.max(widest.nodes.length, ...subs.map(s => Number(s.count) || 0));
        } else if (push(mediaOf(att), inner.url || (att && att.url))) declared += 1;
      }
      // 조각마다 아는 것이 다르다: 사진 수는 가장 큰 값을, 목록은 가장 긴 것을 따로 남긴다.
      best = {declared: Math.max(best.declared, declared), items: items.length > best.items.length ? items : best.items};
    }
    return {...best, set: postId ? `pcb.${postId}` : null};
  };

  if (!found.length) {
    const sample = (document.body && document.body.innerText || '').slice(0, 4000);
    return {status: blocked('') || signal(sample) || 'data_unavailable'};
  }
  const body = longest(found);
  const kind = blocked(body);
  if (kind) return {status: kind};

  // 게시 시각: 대상 글의 것만 쓴다. 후보의 값이 서로 다르면 어느 쪽인지 알 수 없으니 비운다.
  const exact = found.filter(story => ids.has(story.post_id));
  const times = new Set((exact.length ? exact : found).map(story => story.creation_time).filter(Number.isInteger));

  const shared = [];
  const deepShared = story => { if (story && typeof story === 'object') { shared.push(story); Object.values(story).forEach(v => { if (v && v.attached_story_layout) shared.push(v.attached_story_layout.story); }); } };
  found.forEach(story => deepShared(story.attached_story));
  const sharedList = shared.filter(Boolean);
  const own = mediaList(found);
  const extra = mediaList(sharedList);
  const media = [...own.items, ...extra.items.filter(x => !own.items.some(y => y.id === x.id))];
  // 숨은 사진 수는 글 묶음별로 센다(shown: 그 묶음에서 이미 보인 사진). 글과 원글이 같은 사진을 보여 주면 한 번만 센다.
  const within = (a, b) => a.items.length > 0 && a.items.every(x => b.items.some(y => y.id === x.id));
  const larger = extra.declared > own.declared ? extra : own;
  const hiddenSets = (within(own, extra) || within(extra, own)
    ? [{set: larger.set, count: larger.declared - media.length, shown: media}]
    : [own, extra].map(list => ({set: list.set, count: list.declared - list.items.length, shown: list.items}))
  ).filter(x => x.count > 0).map(x => ({...x, shown: x.shown.map(item => item.id)}));

  // --- 반응 수와 첫 댓글: 대상 글의 피드백만 본다(공유한 원글 쪽은 제외) ---
  let likes = null;
  let total = null;
  let first = null;
  const count = value => (Number.isInteger(value) ? value : null);
  const visit = (node, key) => {
    if (!node || typeof node !== 'object') return;
    if (!Array.isArray(node)) {
      if (node.__typename === 'Comment') {
        if (!first && node.depth === 0 && key === 'comments') first = node;
        return;
      }
      if (likes === null) likes = count(node.reaction_count && node.reaction_count.count) ?? count(node.unified_reactors && node.unified_reactors.count);
      if (total === null) total = count(node.total_comment_count) ?? count(node.comment_rendering_instance && node.comment_rendering_instance.comments && node.comment_rendering_instance.comments.total_count);
    }
    for (const [k, value] of Object.entries(node)) {
      if (k !== 'attached_story') visit(value, k === 'edges' || k === 'node' || Array.isArray(node) ? key : k);
    }
  };
  [...focused.entries()].filter(([id]) => ids.has(id)).forEach(([, node]) => visit(node, ''));
  roots.filter(node => ids.has(node.video.id)).forEach(node => visit(node, ''));

  return {
    status: 'ok',
    final_url: here.href,
    body_text: body || '',
    author: nameOf(found),
    taken_at: times.size === 1 ? [...times][0] : null,
    shared_author: nameOf(sharedList),
    shared_text: longest(sharedList),
    media,
    declared_media: media.length + hiddenSets.reduce((sum, x) => sum + x.count, 0),
    hidden_sets: hiddenSets,
    likes,
    comment_count: total,
    comments_state: !comments ? 'not_requested' : first ? 'visible' : total === 0 ? 'empty' : 'unavailable',
    first_comment: comments && first ? {
      id: first.legacy_fbid || first.id || null,
      author: (first.author && first.author.name) || null,
      text: (first.body && first.body.text) || '',
      likes: count(first.feedback && first.feedback.reactors && Number(first.feedback.reactors.count_reduced)),
      reply_count: count(first.feedback && first.feedback.replies_fields && first.feedback.replies_fields.total_count) ?? 0,
    } : null,
  };
};

const reelActionPage = (args) => {
  const here = new URL(location.href);
  if (here.protocol !== 'https:' || !/(^|\.)facebook\.com$/.test(here.hostname)) return {stop: 'redirect_rejected'};
  if (/^\/(login|recover)(\/|\.php|$)/i.test(here.pathname)) return {stop: 'auth_required'};
  if (/^\/(checkpoint|two_step_verification|two_factor)(\/|$)/i.test(here.pathname)) return {stop: 'account_warning'};
  const visible = el => Boolean(el) && Boolean(el.getClientRects) && el.getClientRects().length > 0;
  const all = (sel, root = document) => [...(root ? root.querySelectorAll(sel) : [])];
  if (all('iframe').some(f => visible(f) && /captcha|challenge|turnstile/i.test(f.src || ''))) return {stop: 'captcha'};
  if (all('input[type="password"], input[name="pass"]').some(visible)) return {stop: 'auth_required'};
  const loginBtnRe = /^(?:Facebook에\s*로그인|Log\s+in\s+to\s+Facebook)$/i;
  if (all('[role="button"], button, a[role="button"]').some(b => visible(b) && (loginBtnRe.test((b.getAttribute && b.getAttribute('aria-label')) || '') || loginBtnRe.test((b.innerText || '').trim())))) {
    return {stop: 'auth_required'};
  }
  const snippet = (args.bodyHint || '').trim().split('\n')[0].slice(0, 30);
  for (const box of all('[role="alertdialog"], [role="dialog"]')) {
    if (!visible(box)) continue;
    if (box.querySelector && box.querySelector('[role="article"]')) continue;
    const text = (box.innerText || '').trim();
    if (text.length > 1500 || (snippet && text.includes(snippet))) continue;
    if (/captcha|보안 문자|보안 확인|confirm (?:that )?you(?:'|’)re human|로봇이 아님/i.test(text)) return {stop: 'captcha'};
    if (/계정.{0,20}(?:잠겼|잠겨|정지|경고|제한)|비정상적인 활동|본인 확인|account.{0,30}(?:locked|suspended|restricted)|confirm your identity|unusual activity/i.test(text)) return {stop: 'account_warning'};
    if (/일시적으로 차단|기능을 사용할 수 없|너무 빨리|temporarily blocked|can(?:'|’)t use this feature|going too fast/i.test(text)) return {stop: 'access_restricted'};
    if (/Facebook에서 더 많은 콘텐츠 보기|Facebook에 로그인|로그인해야|로그인하여|계속하려면 로그인|See more on Facebook|log in to (?:continue|facebook)|you must log in/i.test(text)) return {stop: 'auth_required'};
  }
  if (args.expectPath && here.pathname.replace(/\/$/, '') !== args.expectPath.replace(/\/$/, '')) {
    return {navigatedAway: true};
  }

  const comp = document.querySelector('div[role="complementary"]');
  const replyAriaRe = /^(?:.+?\s*전에\s+.+?님의\s*댓글에\s+.+?님이\s*남긴\s*답글|Reply by\s+.+?\s+to\s+.+?'s comment\s+.+?\s+ago)$/i;
  const loadRe = /읽어들이는\s*중|loading/i;
  const counterRe = /^(?:\d[\d,]*\s*개\s*중\s*\d[\d,]*\s*개|\d[\d,]*\s+of\s+\d[\d,]*)$/i;
  const moreRe = /^(?:댓글\s*(?:[\d,]+\s*개\s*)?더\s*보기|이전\s*댓글\s*(?:더\s*)?보기|(?:View|See)\s+(?:more|previous)\s+comments(?:\s*\([\d,]+\))?)$/i;
  const noCommentsRe = /^(?:아직\s*댓글이\s*없습니다\.?|댓글(?:이)?\s*없음|댓글이\s*없습니다\.?|첫\s*번째\s*댓글을\s*남겨\s*보세요\.?|No\s+comments\s+yet\.?|No\s+comments\.?|Be\s+the\s+first\s+to\s+comment\.?)$/i;
  const safeBtn = btn => visible(btn) && !btn.closest('[role="article"], a[href]') && !(btn.querySelector && btn.querySelector('a[href]'));
  const inspectPanelReady = root => {
    if (!root) return {panel: false, ready: false, hasNoComments: false};
    const hasArticle = all('[role="article"]', root).some(a => {
      if (!visible(a)) return false;
      const aria = ((a.getAttribute && a.getAttribute('aria-label')) || '').trim();
      const txt = (a.innerText || '').trim();
      if (!txt || loadRe.test(aria) || loadRe.test(txt)) return false;
      return true;
    });
    const hasCounter = all('span, div', root).some(el => {
      if (!visible(el) || (el.children && el.children.length !== 0)) return false;
      if (el.closest && el.closest('[role="article"], [role="button"], button')) return false;
      return counterRe.test((el.innerText || '').trim());
    });
    const hasMore = all('[role="button"], button', root).some(btn => {
      if (!safeBtn(btn)) return false;
      return moreRe.test((btn.innerText || '').replace(/\s+/g, ' ').trim());
    });
    const hasNoComments = all('span, div, p', root).some(el => {
      if (!visible(el) || (el.children && el.children.length !== 0)) return false;
      if (el.closest && el.closest('[role="article"], [role="button"], button, input, textarea')) return false;
      return noCommentsRe.test((el.innerText || '').replace(/\s+/g, ' ').trim());
    });
    return {panel: true, ready: hasArticle || hasCounter || hasMore || hasNoComments, hasNoComments};
  };
  const excludeOpenRe = /남기기|달기|추가|첨부|스티커|GIF|전환|숨기|신고|정렬|설정|필터|작성|입력|삭제|수정|좋아요|write|add|attach|sticker|switch|hide|report|sort|filter|setting|option|edit|delete|like/i;
  const countOpenRe = /(?:댓글\s*\d[\d,]*\s*개|\d[\d,]*\s*comments?)/i;
  const findOpenBtn = () => {
    let fallback = null;
    for (const btn of all('[role="button"], button')) {
      if (btn.closest && btn.closest('[role="complementary"]')) continue;
      if (!safeBtn(btn)) continue;
      const aria = ((btn.getAttribute && btn.getAttribute('aria-label')) || '').trim();
      if (!aria || excludeOpenRe.test(aria) || !/^(?:댓글|Comments?)(?:\s|$|,)/i.test(aria)) continue;
      if (countOpenRe.test(aria)) return {btn, aria};
      if (!fallback) fallback = {btn, aria};
    }
    return fallback;
  };

  if (args.op === 'open') {
    if (comp) return {panel: true, ready: inspectPanelReady(comp).ready, clicked: false};
    const found = findOpenBtn();
    if (!found) return {panel: false, ready: false, clicked: false};
    found.btn.click();
    const after = document.querySelector('div[role="complementary"]');
    return {panel: Boolean(after), ready: after ? inspectPanelReady(after).ready : false, clicked: true};
  }

  if (args.op === 'checkPanel') {
    return inspectPanelReady(comp);
  }

  if (!comp) {
    const openInfo = findOpenBtn();
    return {panel: false, buttonLabel: openInfo ? openInfo.aria : null};
  }

  if (args.op === 'clickSort') {
    const relRe = /^(?:관련성\s*높은\s*댓글|Most\s+relevant)(?:[\s▾▼]|$)/i;
    for (const btn of all('[role="button"], button', comp)) {
      if (!safeBtn(btn)) continue;
      const txt = (btn.innerText || '').replace(/\s+/g, ' ').trim();
      const aria = ((btn.getAttribute && btn.getAttribute('aria-label')) || '').trim();
      if (relRe.test(txt) || relRe.test(aria)) {
        btn.click();
        return {clicked: true};
      }
    }
    return {clicked: false};
  }

  if (args.op === 'pickSortAll') {
    const allStartRe = /^(?:모든\s*댓글|All\s+comments)/i;
    const sels = ['[role="menuitem"]', '[role="menuitemradio"]', '[role="option"]', '[role="menu"] [role="button"]', '[role="listbox"] [role="button"]', '[role="dialog"] [role="button"]'];
    for (const sel of sels) {
      for (const item of all(sel)) {
        if (!safeBtn(item)) continue;
        const txt = (item.innerText || '').trim();
        const aria = ((item.getAttribute && item.getAttribute('aria-label')) || '').trim();
        if ((txt && allStartRe.test(txt)) || (aria && allStartRe.test(aria))) {
          item.click();
          return {picked: true};
        }
      }
    }
    return {picked: false};
  }

  const countArticles = () => {
    let total = 0;
    let topCount = 0;
    let loading = false;
    for (const a of all('[role="article"]', comp)) {
      const aria = ((a.getAttribute && a.getAttribute('aria-label')) || '').trim();
      const txt = (a.innerText || '').trim();
      if ((a.getAttribute && a.getAttribute('role') === 'status') || loadRe.test(aria) || loadRe.test(txt)) {
        loading = true;
        continue;
      }
      if (!txt) continue;
      total += 1;
      if (!replyAriaRe.test(aria)) topCount += 1;
    }
    return {total, topCount, loading};
  };

  if (args.op === 'count') {
    return countArticles();
  }

  if (args.op === 'clickMore') {
    const counts = countArticles();
    if (args.limit != null && counts.topCount >= args.limit) return {...counts, clicked: false, reachedLimit: true};
    for (const btn of all('[role="button"], button', comp)) {
      if (!safeBtn(btn)) continue;
      const txt = (btn.innerText || '').replace(/\s+/g, ' ').trim();
      if (moreRe.test(txt)) {
        btn.click();
        return {...counts, clicked: true};
      }
    }
    return {...counts, clicked: false};
  }

  if (args.op === 'clickReply') {
    const replyBtnRe = /^(?![\s\S]*(?:숨기|\bhide\b|답글\s*달기))[\s\S]*(?:답글\s*[\d,]+\s*개|답글\s*(?:모두\s*)?더\s*보기|이전\s*답글\s*(?:더\s*)?보기|[\d,]+\s*repl(?:y|ies)|(?:view|see)\s+(?:all\s+|more\s+|previous\s+)?replies)/i;
    const articles = all('[role="article"]', comp).length;
    for (const btn of all('[role="button"], button', comp)) {
      if (!safeBtn(btn)) continue;
      const txt = (btn.innerText || '').replace(/\s+/g, ' ').trim();
      if (!txt || !replyBtnRe.test(txt)) continue;
      if (btn.getAttribute && btn.getAttribute('data-sipher-reply-clicked') === txt) continue;
      if (btn.setAttribute) btn.setAttribute('data-sipher-reply-clicked', txt);
      btn.click();
      return {articles, clicked: true};
    }
    return {articles, clicked: false};
  }

  if (args.op === 'extract') {
    const openInfo = findOpenBtn();
    const buttonLabel = openInfo ? openInfo.aria : null;
    const articles = all('[role="article"]', comp);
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
    const topArticles = articles.filter(a => !replyAriaRe.test(((a.getAttribute && a.getAttribute('aria-label')) || '').trim()));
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
      while (cur.parentElement && cur.parentElement !== listRoot) cur = cur.parentElement;
      return cur.parentElement === listRoot ? cur : null;
    };
    const replyBtnRe = /^(?![\s\S]*(?:숨기|\bhide\b|답글\s*달기))[\s\S]*(?:답글\s*[\d,]+\s*개|답글\s*(?:모두\s*)?더\s*보기|이전\s*답글\s*(?:더\s*)?보기|[\d,]+\s*repl(?:y|ies)|(?:view|see)\s+(?:all\s+|more\s+|previous\s+)?replies)/i;
    const allCollapsed = [];
    all('[role="button"], button', comp).forEach(btn => {
      if (btn.closest && btn.closest('[role="article"]')) return;
      const t = (btn.innerText || '').replace(/\s+/g, ' ').trim();
      if (t && replyBtnRe.test(t)) allCollapsed.push(t);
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
        all('[role="button"], button', blk).forEach(btn => {
          if (btn.closest && btn.closest('[role="article"]')) return;
          const t = (btn.innerText || '').replace(/\s+/g, ' ').trim();
          if (t && replyBtnRe.test(t)) labels.push(t);
        });
        blockReplyLabels.set(idx, labels);
      }
      return blockToIdx.get(blk);
    };

    const parseAria = raw => {
      const t = (raw || '').trim();
      let m = /^(.+?)\s*전에\s+(.+?)님의\s*댓글에\s+(.+?)님이\s*남긴\s*답글$/.exec(t);
      if (m) return {is_reply: true, relative_time: m[1].trim() || null, reply_to_author: m[2].trim() || null, author: m[3].trim() || null};
      m = /^(.+?)\s*전에\s+(.+?)님이\s*남긴\s*댓글$/.exec(t);
      if (m) return {is_reply: false, relative_time: m[1].trim() || null, reply_to_author: null, author: m[2].trim() || null};
      m = /^Reply by\s+(.+?)\s+to\s+(.+?)'s comment\s+(.+?)\s+ago$/i.exec(t);
      if (m) return {is_reply: true, author: m[1].trim() || null, reply_to_author: m[2].trim() || null, relative_time: m[3].trim() || null};
      m = /^Comment by\s+(.+?)\s+(.+?)\s+ago$/i.exec(t);
      if (m) return {is_reply: false, author: m[1].trim() || null, reply_to_author: null, relative_time: m[2].trim() || null};
      return {is_reply: false, author: null, reply_to_author: null, relative_time: null};
    };

    const metaLineRe = /^(?:\d+\s*(?:초|분|시간|일|주|개월|년)|어제|방금|\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|week|weeks)\b|yesterday|just\s+now|좋아요|Like|답글\s*달기|Reply|원본\s*보기\([^)]{0,20}\)|See\s+translation|\d[\d,]{0,9})$/i;
    const parseFallback = rawText => {
      const lines = (rawText || '').split('\n').map(s => s.trim()).filter(Boolean);
      if (!lines.length) return {author: null, text: '', likes: null};
      const author = lines[0] || null;
      const bodyLines = lines.slice(1);
      let runLen = 0;
      while (runLen < bodyLines.length && metaLineRe.test(bodyLines[bodyLines.length - 1 - runLen])) runLen += 1;
      if (!runLen) return {author, text: bodyLines.join('\n').trim(), likes: null};
      const metaRun = bodyLines.slice(bodyLines.length - runLen);
      let metaStart = null;
      for (let idx = 0; idx < metaRun.length; idx++) {
        if (!/^\d+$/.test(metaRun[idx].replace(/,/g, ''))) { metaStart = idx; break; }
      }
      if (metaStart === null) return {author, text: bodyLines.join('\n').trim(), likes: null};
      const realMeta = metaRun.slice(metaStart);
      const kept = bodyLines.slice(0, bodyLines.length - runLen).concat(metaRun.slice(0, metaStart));
      let likes = null;
      for (let idx = realMeta.length - 1; idx >= 0; idx--) {
        const clean = realMeta[idx].replace(/,/g, '');
        if (/^\d+$/.test(clean)) { likes = Number(clean); break; }
      }
      return {author, text: kept.join('\n').trim(), likes: Number.isInteger(likes) ? likes : null};
    };

    const redactHref = h => (h ? h.split('?')[0].split('#')[0] : null);
    const extractCid = h => {
      if (!h) return null;
      try {
        const v = (new URL(h, location.href).searchParams.get('comment_id') || '').trim();
        return v || null;
      } catch (_) { return null; }
    };

    const parsedItems = [];
    const blockTopCounts = new Map();
    let parseFail = 0;
    for (const a of articles) {
      const ariaRaw = ((a.getAttribute && a.getAttribute('aria-label')) || '').trim();
      const rawText = (a.innerText || '').slice(0, 4000);
      if ((a.getAttribute && a.getAttribute('role') === 'status') || loadRe.test(ariaRaw) || loadRe.test(rawText)) continue;
      if (!rawText.trim()) continue;

      const cidLinks = all('a[href*="comment_id="]', a);
      const textCidLink = cidLinks.find(l => (l.innerText || '').trim());
      const chosenLink = textCidLink || cidLinks[0] || a.querySelector("a[role='link'][href]");
      const href = (chosenLink && chosenLink.href) ? chosenLink.href : null;
      const authorText = textCidLink ? (textCidLink.innerText || '').trim() : '';

      const bodyParts = all('div[dir="auto"]', a)
        .filter(d => !(d.parentElement && d.parentElement.closest && d.parentElement.closest('div[dir="auto"]')))
        .map(d => (d.innerText || '').trim())
        .filter(Boolean);
      const bodyText = bodyParts.join('\n');

      const badges = all('[role="button"]', a)
        .filter(btn => /배지|badge/i.test((btn.getAttribute && btn.getAttribute('aria-label')) || ''))
        .map(btn => (btn.innerText || '').trim())
        .filter(Boolean);

      const bidx = getBlockIdx(a);
      const collapsedLabels = bidx >= 0 ? (blockReplyLabels.get(bidx) || []) : (topArticles.length === 1 ? allCollapsed : []);
      const aria = parseAria(ariaRaw);
      const fb = parseFallback(rawText);
      let author = authorText || aria.author || fb.author;
      if (badges.includes(author)) author = aria.author || null;
      const text = bodyText || fb.text;
      if (!text) { parseFail += 1; continue; }
      parsedItems.push({href, aria, author, text, likes: fb.likes, badges, bidx, collapsedLabels});
      if (!aria.is_reply && bidx >= 0) blockTopCounts.set(bidx, (blockTopCounts.get(bidx) || 0) + 1);
    }

    const collapsedNum = lbl => {
      const m = /답글\s*(\d[\d,]*)\s*개|(\d[\d,]*)\s*repl(?:y|ies)/i.exec(lbl || '');
      return m ? Number((m[1] || m[2]).replace(/,/g, '')) : 0;
    };

    const comments = [];
    const topIndices = [];
    const seenNodes = [];
    const seenByBlock = new Map();
    const topNodeByBlock = new Map();
    const topNodeByPos = new Map();
    const expandedByParent = new Map();
    const collapsedByParent = new Map();
    let topLevelCount = 0;
    let expandedReplyCount = 0;
    let truncatedByLimit = false;
    const totalTopCount = parsedItems.filter(it => !it.aria.is_reply).length;

    const findParentNode = (bidx, replyTo) => {
      if (topNodeByBlock.has(bidx)) {
        if (replyTo) {
          const arr = seenByBlock.get(bidx) || [];
          for (let i = arr.length - 1; i >= 0; i--) {
            if (seenNodes[arr[i]].author === replyTo) return arr[i];
          }
          return null;
        }
        return topNodeByBlock.get(bidx);
      }
      if (bidx < 0) {
        if (replyTo) {
          for (let i = seenNodes.length - 1; i >= 0; i--) {
            if (seenNodes[i].author === replyTo) return i;
          }
          return null;
        }
        if (topIndices.length === 1) return topNodeByPos.get(topIndices[0]);
      }
      return null;
    };

    for (const item of parsedItems) {
      const isReply = item.aria.is_reply;
      const bidx = item.bidx;
      if (args.limit != null) {
        if (isReply) {
          truncatedByLimit = true;
          const pnid = findParentNode(bidx, item.aria.reply_to_author);
          const rootTop = pnid != null ? seenNodes[pnid].root : null;
          if (rootTop != null) expandedByParent.set(rootTop, (expandedByParent.get(rootTop) || 0) + 1);
          const nid = seenNodes.length;
          seenNodes.push({author: item.author, pos: null, root: rootTop});
          if (bidx >= 0) {
            if (!seenByBlock.has(bidx)) seenByBlock.set(bidx, []);
            seenByBlock.get(bidx).push(nid);
          }
          continue;
        }
        if (topLevelCount >= args.limit) {
          truncatedByLimit = true;
          break;
        }
      }

      const cid = extractCid(item.href) || redactHref(item.href);
      let parentId = null;
      let rootTop = null;
      if (isReply) {
        const pnid = findParentNode(bidx, item.aria.reply_to_author);
        if (pnid != null) {
          const ppos = seenNodes[pnid].pos;
          if (ppos != null) parentId = comments[ppos].id;
          rootTop = seenNodes[pnid].root;
          if (rootTop != null) expandedByParent.set(rootTop, (expandedByParent.get(rootTop) || 0) + 1);
        }
        expandedReplyCount += 1;
      }

      const curPos = comments.length;
      comments.push({
        id: cid,
        author: item.author,
        text: item.text,
        likes: item.likes,
        reply_count: 0,
        is_reply: isReply,
        parent_id: parentId,
        reply_to_author: item.aria.reply_to_author,
        relative_time: item.aria.relative_time,
        badges: item.badges,
      });
      const nid = seenNodes.length;
      seenNodes.push({author: item.author, pos: curPos, root: isReply ? rootTop : curPos});
      if (bidx >= 0) {
        if (!seenByBlock.has(bidx)) seenByBlock.set(bidx, []);
        seenByBlock.get(bidx).push(nid);
      }
      if (!isReply) {
        topIndices.push(curPos);
        topNodeByPos.set(curPos, nid);
        topLevelCount += 1;
        if (bidx >= 0) topNodeByBlock.set(bidx, nid);
        if ((bidx >= 0 && blockTopCounts.get(bidx) === 1) || (bidx < 0 && totalTopCount === 1)) {
          const csum = item.collapsedLabels.reduce((acc, l) => acc + collapsedNum(l), 0);
          if (csum > 0) collapsedByParent.set(curPos, csum);
        }
      }
    }

    for (const pos of topIndices) {
      comments[pos].reply_count = (expandedByParent.get(pos) || 0) + (collapsedByParent.get(pos) || 0);
    }

    let counterText = null;
    for (const el of all('span, div', comp)) {
      if (el.children && el.children.length !== 0) continue;
      if (el.closest && el.closest('[role="article"], [role="button"], button')) continue;
      const t = (el.innerText || '').trim();
      if (counterRe.test(t)) counterText = t;
    }
    let panelShown = null;
    let panelTotal = null;
    if (counterText) {
      let m = /(\d[\d,]*)\s*개\s*중\s*(\d[\d,]*)\s*개/.exec(counterText);
      if (m) { panelTotal = Number(m[1].replace(/,/g, '')); panelShown = Number(m[2].replace(/,/g, '')); }
      else {
        m = /(\d[\d,]*)\s+of\s+(\d[\d,]*)/i.exec(counterText);
        if (m) { panelShown = Number(m[1].replace(/,/g, '')); panelTotal = Number(m[2].replace(/,/g, '')); }
      }
    }

    const hasMore = all('[role="button"], button', comp).some(btn => {
      if (btn.closest && btn.closest('[role="article"]')) return false;
      const t = (btn.innerText || '').replace(/\s+/g, ' ').trim();
      return moreRe.test(t);
    });
    const hasNoComments = inspectPanelReady(comp).hasNoComments;

    let btnCount = null;
    if (buttonLabel) {
      const m = /(?:댓글\s*(\d[\d,]*)\s*개|(\d[\d,]*)\s*comments?)/i.exec(buttonLabel);
      if (m) btnCount = Number((m[1] || m[2]).replace(/,/g, ''));
    }

    const totalCollapsed = allCollapsed.length;
    let state;
    if (comments.length === 0) {
      const trulyEmpty = !args.panelNotReady
        && articles.length === 0
        && !(btnCount != null && btnCount > 0)
        && (hasNoComments || panelTotal === 0);
      state = trulyEmpty ? 'empty' : 'unavailable';
    } else {
      const panelShortfall = (panelShown != null && panelTotal != null && panelShown < panelTotal)
        || (panelShown == null && panelTotal != null && panelTotal > Math.max(topLevelCount, comments.length));
      const incomplete = parseFail > 0 || hasMore || totalCollapsed > 0 || truncatedByLimit || panelShortfall || Boolean(args.stoppedNoGrowth) || Boolean(args.budgetStopped);
      state = incomplete ? 'partial' : 'visible';
    }

    return {
      panel: true,
      comments,
      comments_state: state,
      comments_meta: {
        panel_present: true,
        panel_counter_text: counterText,
        panel_shown_count: panelShown,
        panel_total_count: panelTotal,
        button_comment_count: btnCount,
        has_more_button: hasMore,
        top_level_count: topLevelCount,
        expanded_reply_count: expandedReplyCount,
        collapsed_reply_threads: totalCollapsed,
      },
    };
  }
  return {};
};

const collectReelComments = async (postResult) => {
  let expectPath = '';
  try { expectPath = new URL(postResult.final_url).pathname; } catch (_) { return postResult; }
  if (!/^\/reels?\/\d+\/?$/i.test(expectPath)) return postResult;

  const bodyHint = postResult.body_text || '';
  const hasTime = () => Date.now() - started < target.budget_ms - 4000;
  const callReel = async (op, extra = {}) => {
    try { return await tab.evaluate(reelActionPage, {op, expectPath, bodyHint, ...extra}); }
    catch (_) { return {evalError: true}; }
  };

  const PANEL_WAIT_MS = 15000;
  let opened = await callReel('open');
  if (opened.stop) return {status: opened.stop};
  if (opened.navigatedAway) return postResult;
  if (!opened.ready && (opened.clicked || opened.panel)) {
    const waitStart = Date.now();
    while (hasTime() && Date.now() - waitStart < PANEL_WAIT_MS) {
      await nap(250);
      const next = await callReel('checkPanel');
      if (next.stop) return {status: next.stop};
      if (next.navigatedAway) return postResult;
      if (next.evalError) continue;
      opened = next;
      if (opened.panel && opened.ready) break;
    }
  }
  if (!opened.panel) return postResult;

  if (!opened.ready) {
    const ext = await callReel('extract', {limit: target.limit ?? null, stoppedNoGrowth: false, budgetStopped: !hasTime(), panelNotReady: true});
    if (ext.stop) return {status: ext.stop};
    if (ext.navigatedAway) return postResult;
    if (!ext.panel || !Array.isArray(ext.comments)) {
      return {
        ...postResult,
        comments_state: 'unavailable',
        reel_comments: [],
        comments_meta: {
          panel_present: true,
          panel_counter_text: null,
          panel_shown_count: null,
          panel_total_count: null,
          button_comment_count: null,
          has_more_button: false,
          top_level_count: 0,
          expanded_reply_count: 0,
          collapsed_reply_threads: 0,
          more_clicks: 0,
          stopped_no_growth: false,
          sort_switched: false,
        },
      };
    }
    return {
      ...postResult,
      comments_state: ext.comments_state,
      reel_comments: ext.comments,
      comments_meta: {
        ...ext.comments_meta,
        more_clicks: 0,
        stopped_no_growth: false,
        sort_switched: false,
      },
    };
  }

  let sortSwitched = false;
  const sortClick = await callReel('clickSort');
  if (sortClick.stop) return {status: sortClick.stop};
  if (sortClick.navigatedAway) return postResult;
  if (sortClick.clicked) {
    for (let i = 0; i < 8 && hasTime(); i++) {
      await nap(120);
      const picked = await callReel('pickSortAll');
      if (picked.stop) return {status: picked.stop};
      if (picked.navigatedAway) return postResult;
      if (picked.picked) {
        sortSwitched = true;
        for (let w = 0; w < 12 && hasTime(); w++) {
          await nap(120);
          const cur = await callReel('count');
          if (cur.stop) return {status: cur.stop};
          if (cur.navigatedAway || cur.evalError || !cur.loading) break;
        }
        break;
      }
    }
  }

  let moreClicks = 0;
  let stoppedNoGrowth = false;
  let budgetStopped = false;
  while (true) {
    if (!hasTime()) { budgetStopped = true; break; }
    const step = await callReel('clickMore', {limit: target.limit ?? null});
    if (step.stop) return {status: step.stop};
    if (step.navigatedAway || step.evalError || !step.clicked) break;
    const beforeTotal = step.total || 0;
    moreClicks += 1;
    let grew = false;
    for (let i = 0; i < 30 && hasTime(); i++) {
      await nap(200);
      const cur = await callReel('count');
      if (cur.stop) return {status: cur.stop};
      if (cur.navigatedAway || cur.evalError) break;
      if ((cur.total || 0) > beforeTotal && !cur.loading) { grew = true; break; }
    }
    if (!grew) {
      if (!hasTime()) budgetStopped = true;
      else stoppedNoGrowth = true;
      break;
    }
  }

  if (target.limit == null) {
    while (true) {
      if (!hasTime()) { budgetStopped = true; break; }
      const step = await callReel('clickReply');
      if (step.stop) return {status: step.stop};
      if (step.navigatedAway || step.evalError || !step.clicked) break;
      const beforeArticles = step.articles || 0;
      for (let i = 0; i < 8 && hasTime(); i++) {
        await nap(100);
        const cur = await callReel('count');
        if (cur.stop) return {status: cur.stop};
        if (cur.navigatedAway || cur.evalError || (cur.total || 0) > beforeArticles) break;
      }
    }
  }

  const ext = await callReel('extract', {limit: target.limit ?? null, stoppedNoGrowth, budgetStopped});
  if (ext.stop) return {status: ext.stop};
  if (!ext.panel || !Array.isArray(ext.comments)) return postResult;
  return {
    ...postResult,
    comments_state: ext.comments_state,
    reel_comments: ext.comments,
    comments_meta: {
      ...ext.comments_meta,
      more_clicks: moreClicks,
      stopped_no_growth: stoppedNoGrowth,
      sort_switched: sortSwitched,
    },
  };
};

// 부하가 큰 PC에서는 브라우저 명령이 늦게 끝난다. 같은 탭에서 다시 읽을 뿐 글을 다시 열지 않는다.
const read = async (args, tries) => {
  let last = {status: 'timeout'};
  // 첫 읽기는 예산과 상관없이 한다: 연 화면이 경고인지 모른 채 넘어가지 않는다.
  for (let i = 0; i < tries && (!i || Date.now() - started < target.budget_ms); i++) {
    if (i) await nap(1000);
    try { last = await tab.evaluate(readPage, args); } catch (_) { last = {status: 'timeout'}; }
    if (last && !['timeout', 'data_unavailable'].includes(last.status)) break;
  }
  return last || {status: 'data_unavailable'};
};
const stay = async range => { const from = Date.now(); await nap(pick(range)); dwell.push(Date.now() - from); };

if (target.mcp_mode === 'bootstrap') {
  globalThis.__sipherFb = {readPage, reelActionPage, nap, pick};
} else {
try {
  tab = await openTab(target.url, {waitUntil: 'domcontentloaded'});
  const gate = await read({mode: target.mode, quick: true}, 1);
  if (!['ok', 'timeout'].includes(gate.status)) {
    result = gate;
  } else if (target.mode === 'post') {
    await stay(target.dwell_ms);
    result = await read({mode: 'post', comments: target.comments}, 3);
    if (result && result.status === 'ok' && target.comments) {
      result = await collectReelComments(result);
    }
  } else {
    const seen = [];
    let state;
    const album = new URL(target.url).searchParams.get('set') || '';
    for (;;) {
      await stay(target.dwell_ms);
      state = await read({mode: 'viewer', previous: seen.length ? seen[seen.length - 1].url : undefined}, 3);
      if (state.status !== 'ok' || seen.some(p => p.id === state.id)) break;
      if (album.startsWith('pcb.') && new URL(state.page_url).searchParams.get('set') !== album) {
        // 글의 묶음을 벗어났다. 여기부터는 다른 글의 사진이다.
        if (seen.length) seen[seen.length - 1].has_next = false;
        break;
      }
      seen.push(state);
      if (!state.has_next || seen.length >= target.max_photos) break;
      // 다음 사진에 머물고 읽을 시간이 없으면 넘기지 않고 여기서 나눈다.
      if (Date.now() - started + target.dwell_ms[1] >= target.budget_ms) break;
      await tab.evaluate(() => {
        [...document.querySelectorAll('[aria-label="다음 사진"], [aria-label="Next photo"]')]
          .find(el => el.getClientRects().length > 0).click();
      });
    }
    // 경고 화면은 이미 읽은 사진이 있어도 그대로 알린다.
    const soft = ['ok', 'data_unavailable', 'timeout', 'not_found'].includes(state.status);
    // unread: 넘긴 화면을 끝내 읽지 못했다. 경고일 수 있으니 새 탭을 더 열지 않게 알린다.
    result = soft && seen.length ? {status: 'ok', photos: seen, unread: state.status === 'timeout'} : state.status === 'ok' ? {status: 'data_unavailable'} : state;
  }
} catch (_) {
  // 탭을 여는 중에 실패하면 탭이 남았는지 확인할 수 없다.
  result = {status: 'timeout', cleanup_failed: !tab};
} finally {
  if (tab) {
    try { await closeTab(tab); } catch (_) {
      if (!result) result = {status: 'cleanup_failed'};
      result.cleanup_failed = true;
    }
  }
}
result.dwell_ms = dwell;
console.log('SIPHER_FACEBOOK_ASIDE:' + JSON.stringify(result));
}
