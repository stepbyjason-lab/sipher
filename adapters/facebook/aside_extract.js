// Facebook aside extractor. 대상 글 하나의 페이지 JSON과 보이는 화면만 읽는다.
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
  if (all('input[type="password"]').some(visible)) return {status: 'auth_required'};
  if (quick) return {status: 'ok'};

  const signal = text => {
    if (/captcha|보안 문자|보안 확인|confirm (?:that )?you(?:'|’)re human|로봇이 아님/i.test(text)) return 'captcha';
    if (/계정.{0,20}(?:잠겼|잠겨|정지|경고|제한)|비정상적인 활동|본인 확인|account.{0,30}(?:locked|suspended|restricted)|confirm your identity|unusual activity/i.test(text)) return 'account_warning';
    if (/일시적으로 차단|기능을 사용할 수 없|너무 빨리|temporarily blocked|can(?:'|’)t use this feature|going too fast/i.test(text)) return 'access_restricted';
    if (/콘텐츠를 (?:이용할|사용할|볼) 수 없|페이지를 사용할 수 없|content isn(?:'|’)t available|page isn(?:'|’)t available/i.test(text)) return 'not_found';
    if (/로그인해야|로그인하여|계속하려면 로그인|log in to (?:continue|facebook)|you must log in/i.test(text)) return 'auth_required';
    return null;
  };
  const blocked = bodyText => {
    const snippet = (bodyText || '').trim().split('\n')[0].slice(0, 30);
    for (const box of all('[role="alertdialog"], [role="dialog"]')) {
      if (!visible(box)) continue;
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

try {
  tab = await openTab(target.url, {waitUntil: 'domcontentloaded'});
  const gate = await read({mode: target.mode, quick: true}, 1);
  if (!['ok', 'timeout'].includes(gate.status)) {
    result = gate;
  } else if (target.mode === 'post') {
    await stay(target.dwell_ms);
    result = await read({mode: 'post', comments: target.comments}, 3);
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
