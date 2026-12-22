// ==UserScript==
// @name         gphotos-immich-prune
// @namespace    https://github.com/nathanrcast/gphotos-immich-prune
// @version      0.4.0
// @description  Export a Google Photos inventory, then move Immich-verified items to Google Trash. Trash from plan is the only action that changes Google; Download from plan only asks Google to build zips.
// @license      MIT
// @homepageURL  https://github.com/nathanrcast/gphotos-immich-prune
// @downloadURL  https://raw.githubusercontent.com/nathanrcast/gphotos-immich-prune/main/userscript/gphotos-immich-prune.user.js
// @updateURL    https://raw.githubusercontent.com/nathanrcast/gphotos-immich-prune/main/userscript/gphotos-immich-prune.user.js
// @match        https://photos.google.com/*
// @grant        unsafeWindow
// @run-at       document-idle
// ==/UserScript==

// RPC ids, request payload shapes and response field positions are adapted from
// Google Photos Toolkit (c) 2024 xob0t, MIT. See THIRD_PARTY_NOTICES.
// These are undocumented internal endpoints and may change without notice.

(function () {
  'use strict';

  const VERSION = 1;
  const PLAN_MAX_AGE_MS = 7 * 24 * 3600 * 1000;
  const TRASH_BATCH = 25;
  const INFO_BATCH = 100;
  const JITTER_MIN = 350;
  const JITTER_MAX = 750;
  const MAX_ATTEMPTS = 6;
  const BACKOFF_BASE_MS = 2000;
  const BACKOFF_CAP_MS = 120000;
  const SHARED_MAX_AGE_MS = 3600 * 1000;
  const ALBUM_RESUME_MS = 24 * 3600 * 1000;
  const DL_POLL_MS = 10000;
  const DL_GIVE_UP_MS = 15 * 60 * 1000;
  const DL_GAP_MS = 30000;
  const DL_MAX_ITEMS = 500;
  const DL_UNKNOWN_SIZE = 5 * 1024 * 1024;
  const TRASH_ACTION = 1; // XwAOJf action 1 = move to Trash. Nothing else is ever sent.

  // ---------- utils ----------
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const jitter = () => sleep(JITTER_MIN + Math.random() * (JITTER_MAX - JITTER_MIN));
  const nowMs = () => Date.now();

  class AuthError extends Error {}
  class RpcRejected extends Error {
    constructor(rpcid, code) { super(`${rpcid} rejected (${code})`); this.rpcid = rpcid; this.code = code; }
  }
  class Stopped extends Error {}

  let stopRequested = false;
  let busy = false;
  const checkStop = () => { if (stopRequested) throw new Stopped('stopped'); };

  // ---------- session tokens ----------
  function readTokens() {
    const w = unsafeWindow.WIZ_global_data;
    if (!w || !w.SNlM0e) throw new AuthError('WIZ_global_data not available; reload the Google Photos tab');
    return {
      at: w.SNlM0e, sid: w.FdrFJe, bl: w.cfb2h, path: w.eptZe || '/',
      rapt: typeof w.Dbw5Ud === 'string' ? w.Dbw5Ud : null,
      account: w.oPEP7c || null,
    };
  }

  // ---------- batchexecute ----------
  async function rpcOnce(rpcid, payload, t) {
    const body = `f.req=${encodeURIComponent(JSON.stringify([[[rpcid, JSON.stringify(payload), null, 'generic']]]))}&at=${encodeURIComponent(t.at)}&`;
    const params = { rpcids: rpcid, 'source-path': location.pathname, 'f.sid': t.sid, bl: t.bl, pageId: 'none', rt: 'c' };
    if (t.rapt) params.rapt = t.rapt;
    const qs = Object.keys(params).map((k) => `${k}=${encodeURIComponent(params[k])}`).join('&');
    const url = `https://photos.google.com${t.path}data/batchexecute?${qs}`;
    const res = await fetch(url, {
      method: 'POST', credentials: 'include',
      headers: { 'content-type': 'application/x-www-form-urlencoded;charset=UTF-8' },
      body, signal: AbortSignal.timeout(60000),
    });
    return res;
  }

  // Serial: every call waits for jitter first; callers never run in parallel.
  async function rpc(rpcid, payload) {
    let tokens = readTokens();
    let authRetried = false;
    for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
      checkStop();
      await jitter();
      let res;
      try {
        res = await rpcOnce(rpcid, payload, tokens);
      } catch (e) {
        if (e.name === 'AuthError') throw e;
        await backoff(rpcid, attempt, `network: ${e.message}`);
        continue;
      }
      if (res.status === 429 || res.status >= 500) {
        await backoff(rpcid, attempt, `HTTP ${res.status}`);
        continue;
      }
      if (res.status === 400 || res.status === 401 || res.status === 403) {
        if (!authRetried) {
          authRetried = true;
          log(`HTTP ${res.status} on ${rpcid}: re-reading session tokens`);
          tokens = readTokens();
          continue;
        }
        throw new AuthError(`HTTP ${res.status} after re-reading tokens`);
      }
      if (!res.ok) { await backoff(rpcid, attempt, `HTTP ${res.status}`); continue; }
      const text = await res.text();
      const line = text.split('\n').find((l) => l.includes('wrb.fr'));
      if (!line) {
        if (attempt >= 3) throw new AuthError(`no wrb.fr envelope for ${rpcid}; session may have expired`);
        await backoff(rpcid, attempt, 'no envelope');
        continue;
      }
      let env;
      try { env = JSON.parse(line)[0]; } catch (e) { await backoff(rpcid, attempt, 'unparseable'); continue; }
      const payloadStr = env && env[2];
      if (payloadStr === null || payloadStr === undefined || payloadStr === '') {
        const st = env && env[5];
        const code = Array.isArray(st) ? st[0] : st;
        if (typeof code === 'number') throw new RpcRejected(rpcid, code);
        await backoff(rpcid, attempt, 'empty payload');
        continue;
      }
      return JSON.parse(payloadStr);
    }
    throw new Error(`${rpcid} failed after ${MAX_ATTEMPTS} attempts`);
  }

  async function backoff(rpcid, attempt, why) {
    if (attempt >= MAX_ATTEMPTS) return;
    const d = Math.min(BACKOFF_CAP_MS, BACKOFF_BASE_MS * 2 ** (attempt - 1)) * (0.8 + Math.random() * 0.4);
    log(`${rpcid} ${why}; backing off ${Math.round(d / 1000)}s (attempt ${attempt}/${MAX_ATTEMPTS})`);
    const end = nowMs() + d;
    while (nowMs() < end) { checkStop(); await sleep(500); }
  }

  // ---------- parsers (positions from GPTK parser.ts) ----------
  function normTz(v) {
    if (typeof v !== 'number') return null;
    return Math.abs(v) >= 100000 || v === 0 ? v : v * 1000; // seconds -> ms
  }
  const last = (a) => (Array.isArray(a) ? a[a.length - 1] : undefined);

  function parseLibraryItem(it) {
    const ext = last(it) || {};
    return {
      mediaKey: it[0], dedupKey: it[3], timestamp: it[2], tzOffset: normTz(it[4]),
      width: it[1] && it[1][1], height: it[1] && it[1][2],
      duration: ext[76647426] ? ext[76647426][0] : null,
      isLivePhoto: !!ext[146008172],
      isOwned: Array.isArray(it[7]) ? !it[7].some((s) => Array.isArray(s) && s.includes(27)) : null,
    };
  }
  function parseLibraryPage(d) {
    return { items: (d && d[0] || []).map(parseLibraryItem), nextPageId: d && d[1], lastTs: d && parseInt(d[2]) };
  }
  function parseAlbum(a) {
    const ext = (last(a) || {})[72930366] || [];
    return { mediaKey: a[0], title: ext[1], isShared: !!ext[4], authKey: ext[5] || null, itemCount: ext[3] };
  }
  function parseAlbumsPage(d) {
    return { items: (d && d[0] || []).map(parseAlbum), nextPageId: d && d[1] };
  }
  function parseAlbumItemsPage(d) {
    return { items: (d && d[1] || []).map((i) => ({ mediaKey: i[0], dedupKey: i[3], timestamp: i[2] })), nextPageId: d && d[2] };
  }
  function parseLinksPage(d) {
    return { items: (d && d[0] || []).map((i) => ({ mediaKey: i[6], linkId: i[17] })), nextPageId: d && d[1] };
  }
  function parseBulkInfo(d) {
    return (d || []).map((i) => {
      const tail = last(i && i[1]) || [];
      return {
        mediaKey: i[0], fileName: i[1] && i[1][3], size: i[1] && i[1][9],
        takesUpSpace: tail[0] == null ? null : tail[0] === 1,
        isOriginalQuality: tail[2] == null ? null : tail[2] === 2,
      };
    });
  }
  function parseItemExt(d) {
    const x = (d && d[0]) || [];
    const albums = Array.isArray(x[19]) ? x[19].map(parseAlbum) : null;
    const src = x[27] && x[27][0];
    return {
      mediaKey: x[0], dedupKey: x[11], fileName: x[2], size: x[5], width: x[6], height: x[7],
      albums, sourceCode: src == null ? null : src, // 3 = shared, 4 = partner shared
      takesUpSpace: x[30] && x[30][0] != null ? x[30][0] === 1 : null,
      isOriginalQuality: x[30] && x[30][2] != null ? x[30][2] === 2 : null,
    };
  }

  // ---------- RPC wrappers ----------
  const api = {
    library: (pageId, ts, size) => rpc('lcxiM', [pageId, ts, size, null, 1, 3]).then((d) => ({ raw: d, ...parseLibraryPage(d) })),
    albums: (pageId) => rpc('Z5xsfc', [pageId, null, null, null, 1, null, null, 100, [2], 5]).then((d) => ({ raw: d, ...parseAlbumsPage(d) })),
    albumItems: (key, pageId, authKey) => rpc('snAcKc', [key, pageId, null, authKey]).then((d) => ({ raw: d, ...parseAlbumItemsPage(d) })),
    links: (pageId) => rpc('F2A0H', [pageId, null, 2, null, 3]).then((d) => ({ raw: d, ...parseLinksPage(d) })),
    bulkInfo: (keys) => rpc('EWgK9e', [[[keys.map((k) => [k])], [[null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, null, [], null, null, null, null, null, null, null, null, null, null, []]]]])
      .then((d) => { const r = d && d[0] && d[0][1]; return { raw: r, items: parseBulkInfo(r) }; }),
    itemExt: (key) => rpc('fDcn4b', [key, 1, null, null, 1]).then((d) => ({ raw: d, ...parseItemExt(d) })),
    zipToken: (mediaKeys) => rpc('yCLA7', [mediaKeys.map((k) => [k])]).then((d) => ({ raw: d, token: typeof (d && d[0]) === 'string' ? d[0] : null })),
    zipStatus: (token) => rpc('dnv2s', [[token]]).then((d) => {
      const f = d && d[0] && d[0][0] && d[0][0][0] && d[0][0][0][2] && d[0][0][0][2][0];
      return { fileName: f && f[0], downloadUrl: f && f[1], downloadSize: f && f[2] };
    }),
    trash: (dedupKeys) => rpc('XwAOJf', [null, TRASH_ACTION, dedupKeys, 3]),
  };

  // ---------- IndexedDB ----------
  let dbp = null;
  function db() {
    if (!dbp) {
      dbp = new Promise((resolve, reject) => {
        const rq = indexedDB.open('gphotos-immich-prune', 1);
        rq.onupgradeneeded = () => {
          const d = rq.result;
          d.createObjectStore('records', { keyPath: 'mediaKey' });
          d.createObjectStore('shared', { keyPath: 'k' });
          d.createObjectStore('meta', { keyPath: 'k' });
          d.createObjectStore('trashlog', { keyPath: 'mediaKey' });
        };
        rq.onsuccess = () => resolve(rq.result);
        rq.onerror = () => reject(rq.error);
      });
    }
    return dbp;
  }
  const wrap = (rq) => new Promise((res, rej) => { rq.onsuccess = () => res(rq.result); rq.onerror = () => rej(rq.error); });
  async function idbGet(store, key) { const d = await db(); return wrap(d.transaction(store).objectStore(store).get(key)); }
  async function idbAll(store) { const d = await db(); return wrap(d.transaction(store).objectStore(store).getAll()); }
  async function idbPutMany(store, vals) {
    const d = await db();
    return new Promise((res, rej) => {
      const tx = d.transaction(store, 'readwrite');
      const os = tx.objectStore(store);
      vals.forEach((v) => os.put(v));
      tx.oncomplete = () => res();
      tx.onerror = () => rej(tx.error);
    });
  }
  async function idbClear(store) { const d = await db(); return wrap(d.transaction(store, 'readwrite').objectStore(store).clear()); }
  const metaGet = async (k) => { const r = await idbGet('meta', k); return r ? r.v : undefined; };
  const metaSet = (k, v) => idbPutMany('meta', [{ k, v }]);

  async function ensureAccount(t) {
    if (!t.account) throw new Error('cannot read the Google account id; reload the tab');
    const saved = await metaGet('account');
    if (saved === undefined) await metaSet('account', t.account);
    else if (saved !== t.account) throw new Error('saved progress belongs to another Google account; press "Reset saved progress" (download the trash log first if you need it), then retry');
  }

  // ---------- scope ----------
  function readScope() {
    const year = parseInt(ui.year.value, 10);
    const from = ui.from.value, to = ui.to.value;
    let lo, hi, key;
    if (year) { lo = Date.UTC(year, 0, 1); hi = Date.UTC(year + 1, 0, 1); key = `y${year}`; }
    else if (from || to) {
      lo = from ? Date.parse(from + 'T00:00:00Z') : Date.UTC(1990, 0, 1);
      hi = to ? Date.parse(to + 'T00:00:00Z') + 86400000 : Date.now() + 2 * 86400000;
      key = `r${from || ''}_${to || ''}`;
    } else { lo = Date.UTC(1990, 0, 1); hi = Date.now() + 2 * 86400000; key = 'all'; }
    if (isNaN(lo) || isNaN(hi)) throw new Error('bad date scope');
    return { key, lo, hi, year: year || null, from: from || null, to: to || null };
  }
  const localMs = (r) => (r.timestamp == null ? null : r.timestamp + (r.tzOffset || 0));
  const inScope = (r, s) => { const l = localMs(r); return l != null && l >= s.lo && l < s.hi; };
  const yearOf = (r) => new Date(localMs(r)).getUTCFullYear();

  // ---------- shared-album membership ----------
  async function runShared() {
    let st = await metaGet('shared');
    if (!st || (st.done && nowMs() - st.finishedAt > SHARED_MAX_AGE_MS)) {
      await idbClear('shared');
      st = { albums: [], albumsPageId: null, albumsDone: false, linksPageId: null, linksDone: false, links: [], idx: 0, cursor: null, linkIdx: 0, done: false, failed: false };
      await metaSet('shared', st);
    }
    if (st.done) { log('shared-album index is fresh; reusing it'); return st; }
    log('indexing shared albums and shared links');
    const save = () => metaSet('shared', st);
    while (!st.albumsDone) {
      const p = await api.albums(st.albumsPageId);
      st.albums.push(...p.items);
      st.albumsPageId = p.nextPageId || null;
      st.albumsDone = !p.nextPageId;
      await save();
      log(`albums listed: ${st.albums.length}`);
    }
    while (!st.linksDone) {
      const p = await api.links(st.linksPageId);
      st.links.push(...p.items.filter((l) => l.mediaKey));
      st.linksPageId = p.nextPageId || null;
      st.linksDone = !p.nextPageId;
      await save();
    }
    const albumKeys = new Set(st.albums.map((a) => a.mediaKey));
    const targets = st.albums.filter((a) => a.isShared).map((a) => ({ key: a.mediaKey, authKey: a.authKey, mustWork: true }));
    for (const l of st.links) {
      if (!targets.some((t) => t.key === l.mediaKey)) targets.push({ key: l.mediaKey, authKey: null, mustWork: albumKeys.has(l.mediaKey) });
    }
    st.targets = targets;
    while (st.idx < targets.length) {
      const t = targets[st.idx];
      await idbPutMany('shared', [{ k: t.key }]);
      try {
        for (;;) {
          const p = await api.albumItems(t.key, st.cursor, t.authKey);
          await idbPutMany('shared', p.items.flatMap((i) => [i.mediaKey, i.dedupKey].filter(Boolean).map((k) => ({ k }))));
          st.cursor = p.nextPageId || null;
          await save();
          if (!st.cursor) break;
        }
      } catch (e) {
        if (e instanceof RpcRejected && !t.mustWork) { log(`link key ${t.key.slice(0, 8)}... is not an album; kept as a shared item key`); st.cursor = null; }
        else if (e instanceof RpcRejected) { st.failed = true; log(`shared album ${t.key.slice(0, 8)}... could not be read: ${e.message}`); st.cursor = null; }
        else throw e;
      }
      st.idx++;
      await save();
      log(`shared sources scanned: ${st.idx}/${targets.length}`);
    }
    st.done = true;
    st.finishedAt = nowMs();
    await save();
    log(st.failed ? 'shared-album index INCOMPLETE: membership will be exported as unknown (kept)' : 'shared-album index complete');
    return st;
  }

  // ---------- library listing (resumable) ----------
  async function runListing(scope) {
    const mk = `list:${scope.key}`;
    let st = (await metaGet(mk)) || { pageId: null, ts: scope.hi + 2 * 86400000, done: false, n: 0 };
    if (st.done) { log(`listing for ${scope.key} already done (${st.n} items)`); return; }
    const lowTs = scope.lo - 2 * 86400000;
    log(st.n ? `resuming listing at ${new Date(st.ts).toISOString().slice(0, 10)} (${st.n} items so far)` : 'listing library');
    for (;;) {
      const p = await api.library(st.pageId, st.ts, 500);
      if (!p.items.length) { st.done = true; await metaSet(mk, st); break; }
      const recs = p.items.filter((r) => r.mediaKey && r.timestamp != null && r.timestamp >= lowTs).map((r) => {
        r.infoDone = false; return r;
      });
      const have = new Set((await Promise.all(recs.map((r) => idbGet('records', r.mediaKey)))).filter(Boolean).map((r) => r.mediaKey));
      await idbPutMany('records', recs.filter((r) => !have.has(r.mediaKey)));
      st.n += recs.length;
      st.pageId = p.nextPageId || null;
      st.ts = p.lastTs ? p.lastTs - 1 : st.ts;
      const oldest = p.items.reduce((m, r) => Math.min(m, r.timestamp ?? Infinity), Infinity);
      if (oldest < lowTs || (!p.nextPageId && !p.lastTs)) st.done = true;
      await metaSet(mk, st);
      setStatus(`listing: ${st.n} items, now at ${new Date(st.ts).toISOString().slice(0, 10)}`);
      if (st.done) break;
    }
    log(`listing done: ${st.n} items`);
  }

  // ---------- filename / size / quality (batch, else per-item) ----------
  async function runInfo(scope) {
    const all = (await idbAll('records')).filter((r) => inScope(r, scope) && !r.infoDone);
    if (!all.length) { log('file info already complete'); return; }
    let mode = (await metaGet('infoMode')) || 'batch';
    log(`file info for ${all.length} items (mode ${mode})`);
    let done = 0;
    const retry = [];
    const infoItem = async (r) => {
      try {
        const x = await api.itemExt(r.mediaKey);
        Object.assign(r, pick(x), { infoDone: true });
        await idbPutMany('records', [r]);
      } catch (e) {
        if (!(e instanceof RpcRejected)) throw e;
        log(`item info rejected for ${r.mediaKey.slice(0, 8)}...; left without a filename (will be kept)`);
        r.infoDone = true; r.infoFailed = true;
        await idbPutMany('records', [r]);
      }
    };
    for (let i = 0; i < all.length;) {
      checkStop();
      if (mode === 'batch') {
        const chunk = all.slice(i, i + INFO_BATCH);
        const res = await api.bulkInfo(chunk.map((r) => r.mediaKey));
        const by = new Map(res.items.map((x) => [x.mediaKey, x]));
        const got = chunk.filter((r) => by.get(r.mediaKey) && by.get(r.mediaKey).fileName);
        if (!got.length) {
          log('batch info EWgK9e returned no fileName; falling back to per-item fDcn4b (slow, run overnight)');
          mode = 'item'; await metaSet('infoMode', mode);
          continue;
        }
        retry.push(...chunk.filter((r) => !got.includes(r)));
        got.forEach((r) => Object.assign(r, pick(by.get(r.mediaKey)), { infoDone: true }));
        await idbPutMany('records', got);
        i += chunk.length; done += got.length;
      } else {
        const r = all[i];
        await infoItem(r);
        i++; done++;
      }
      await metaSet(`info:${scope.key}`, { cursor: i });
      setStatus(`file info: ${i}/${all.length}`);
    }
    if (retry.length) {
      log(`retrying ${retry.length} batch misses per-item`);
      for (let j = 0; j < retry.length; j++) {
        checkStop();
        await infoItem(retry[j]);
        done++;
        setStatus(`file info retry: ${j + 1}/${retry.length}`);
      }
      log(`retried ${retry.length} item(s) per-item`);
    }
    log(`file info done: ${done} items`);
  }
  const pick = (x) => ({ fileName: x.fileName, size: x.size, takesUpSpace: x.takesUpSpace, isOriginalQuality: x.isOriginalQuality });

  // ---------- export ----------
  async function doExport() {
    const scope = readScope();
    const t = readTokens();
    await ensureAccount(t);
    await runListing(scope);
    const shared = await runShared();
    await runInfo(scope);
    const sharedKeys = new Set((await idbAll('shared')).map((x) => x.k));
    const recs = (await idbAll('records')).filter((r) => inScope(r, scope));
    const years = new Map();
    for (const r of recs) {
      const out = {
        mediaKey: r.mediaKey, dedupKey: r.dedupKey, timestamp: r.timestamp, tzOffset: r.tzOffset,
        width: r.width, height: r.height, duration: r.duration, fileName: r.fileName || null, size: r.size ?? null,
        takesUpSpace: r.takesUpSpace ?? null, isOwned: r.isOwned, isLivePhoto: r.isLivePhoto,
        isOriginalQuality: r.isOriginalQuality ?? null,
        inSharedAlbum: shared.failed || !shared.done ? null : (sharedKeys.has(r.mediaKey) || sharedKeys.has(r.dedupKey)),
      };
      const y = yearOf(r);
      if (!years.has(y)) years.set(y, []);
      years.get(y).push(out);
    }
    for (const [y, records] of [...years].sort((a, b) => a[0] - b[0])) {
      download(`google-inventory-${y}.json`, { version: VERSION, tool: 'gphotos-immich-prune', account: t.account,
        exportedAt: new Date().toISOString(), scope: { year: scope.year, from: scope.from, to: scope.to },
        count: records.length, records });
    }
    log(`export finished: ${recs.length} items in ${years.size} file(s). Compare the count with Google's for that year.`);
  }

  // ---------- album export (read-only) ----------
  async function doExportAlbums() {
    const t = readTokens();
    await ensureAccount(t);
    let st = await metaGet('albumExport');
    if (!st || nowMs() - st.startedAt > ALBUM_RESUME_MS) st = { startedAt: nowMs(), albums: null, idx: 0 };
    if (!st.albums) {
      const all = await listAll(api.albums);
      const links = new Set((await listAll(api.links)).map((l) => l.mediaKey));
      st.albums = all.filter((a) => !a.isShared && !links.has(a.mediaKey));
      await metaSet('albumExport', st);
      log(`${all.length} albums, ${st.albums.length} not shared; shared albums are left out`);
    } else log(`resuming album export at ${st.idx + 1}/${st.albums.length}`);
    const known = new Map((await idbAll('records')).filter((r) => r.dedupKey).map((r) => [r.dedupKey, r]));
    for (; st.idx < st.albums.length; st.idx++) {
      const a = st.albums[st.idx];
      setStatus(`albums: ${st.idx + 1}/${st.albums.length}`);
      await metaSet(`albumItems:${a.mediaKey}`, await readAlbum(a, known));
      await metaSet('albumExport', { ...st, idx: st.idx + 1 });
    }
    const albums = [];
    for (const a of st.albums) {
      const { items, complete } = await metaGet(`albumItems:${a.mediaKey}`);
      albums.push({ mediaKey: a.mediaKey, title: a.title || '', isShared: false, itemCount: a.itemCount ?? null, complete, items });
    }
    download('google-albums.json', { version: VERSION, tool: 'gphotos-immich-prune', kind: 'albums', account: t.account,
      exportedAt: new Date().toISOString(), count: albums.length, albums });
    await metaSet('albumExport', null);
    const n = albums.reduce((s, a) => s + a.items.length, 0);
    const unnamed = albums.reduce((s, a) => s + a.items.filter((i) => !i.fileName).length, 0);
    log(`album export finished: ${albums.length} albums, ${n} items${unnamed ? `; ${unnamed} without a filename, so pass --inventory to the CLI` : ''}`);
  }
  async function listAll(fetchPage) {
    const out = [];
    let pid = null;
    do {
      const p = await fetchPage(pid);
      out.push(...p.items);
      if (p.nextPageId && p.nextPageId === pid) throw new Error('Google repeated a page; listing is not advancing');
      pid = p.nextPageId || null;
    } while (pid);
    return out;
  }
  async function readAlbum(a, known) {
    let items, complete = true;
    try {
      items = await listAll((pid) => api.albumItems(a.mediaKey, pid, a.authKey)
        .then((p) => ({ items: (p.raw && p.raw[1] || []).map(parseLibraryItem), nextPageId: p.nextPageId })));
    } catch (e) {
      if (!(e instanceof RpcRejected)) throw e;
      log(`album "${a.title}" could not be read: ${e.message}`);
      return { items: [], complete: false };
    }
    if (typeof a.itemCount === 'number' && items.length < a.itemCount) {
      complete = false;
      log(`album "${a.title}": Google says ${a.itemCount} items, read ${items.length}`);
    }
    const unnamed = [];
    for (const i of items) {
      const r = known.get(i.dedupKey);
      if (r && r.fileName) Object.assign(i, pick(r), { mediaKey: r.mediaKey });
      else unnamed.push(i);
    }
    for (let i = 0; i < unnamed.length; i += INFO_BATCH) {
      const chunk = unnamed.slice(i, i + INFO_BATCH);
      try {
        const by = new Map((await api.bulkInfo(chunk.map((x) => x.mediaKey))).items.map((x) => [x.mediaKey, x]));
        chunk.forEach((x) => by.has(x.mediaKey) && Object.assign(x, pick(by.get(x.mediaKey))));
      } catch (e) { if (!(e instanceof RpcRejected)) throw e; }
    }
    return { items, complete };
  }

  // ---------- probe ----------
  function b64Hex(s) {
    try {
      const b = atob(String(s).replace(/-/g, '+').replace(/_/g, '/').padEnd(Math.ceil(String(s).length / 4) * 4, '='));
      return { bytes: b.length, hex: [...b].map((c) => c.charCodeAt(0).toString(16).padStart(2, '0')).join('') };
    } catch (e) { return { error: 'not base64' }; }
  }
  async function doProbe() {
    const out = { tool: 'probe', at: new Date().toISOString(), tokensPresent: Object.keys(readTokens()).filter((k) => readTokens()[k]) };
    const step = async (name, fn) => {
      try { out[name] = await fn(); log(`probe ${name}: ok`); }
      catch (e) { out[name] = { error: String(e.message || e) }; log(`probe ${name}: ${e.message}`); if (e instanceof AuthError) throw e; }
    };
    let items = [];
    await step('lcxiM', async () => {
      const p = await api.library(null, Date.now() + 86400000, 5);
      items = p.items.slice(0, 5);
      return { raw: p.raw, parsed: items, nextPageId: p.nextPageId, lastTs: p.lastTs };
    });
    const keys = items.map((i) => i.mediaKey);
    await step('EWgK9e', async () => { const r = await api.bulkInfo(keys); return { carriesFileName: r.items.some((i) => i.fileName), raw: r.raw, parsed: r.items }; });
    await step('fDcn4b', async () => { const o = []; for (const k of keys) { const r = await api.itemExt(k); o.push({ raw: r.raw, parsed: { ...r, raw: undefined } }); } return o; });
    out.dedupKeyDecoding = items.map((i) => ({ dedupKey: i.dedupKey, ...b64Hex(i.dedupKey) }));
    let albums = [];
    await step('Z5xsfc', async () => { const p = await api.albums(null); albums = p.items; return { raw: p.raw, parsed: p.items, shared: p.items.filter((a) => a.isShared).length }; });
    await step('snAcKc', async () => {
      const a = albums.find((x) => x.isShared);
      if (!a) return 'no shared album on the first page of albums';
      const p = await api.albumItems(a.mediaKey, null, a.authKey);
      return { album: a, raw: p.raw, parsed: p.items.slice(0, 5) };
    });
    await step('sharedKeyCheck', async () => {
      const all = [];
      let pid = null;
      do { const p = await api.albums(pid); all.push(...p.items); pid = p.nextPageId || null; } while (pid);
      const shared = all.filter((a) => a.isShared);
      log(`probe: ${all.length} albums, ${shared.length} shared. Compare sharedAlbumCount with the number of shared albums on photos.google.com/sharing (including albums others shared that you joined or added to).`);
      const res = { albumCount: all.length, sharedAlbumCount: shared.length };
      if (!shared.length) { res.note = 'no shared album'; return res; }
      const a = shared[0];
      const ai = await api.albumItems(a.mediaKey, null, a.authKey);
      const checks = [];
      for (const it of ai.items.filter((x) => typeof x.timestamp === 'number').slice(0, 5)) {
        const lib = await api.library(null, it.timestamp + 1, 50);
        const byMk = lib.items.find((l) => l.mediaKey === it.mediaKey);
        const byDk = byMk ? null : lib.items.find((l) => it.dedupKey && l.dedupKey === it.dedupKey);
        const found = byMk || byDk;
        const c = { match: byMk ? 'mediaKey' : byDk ? 'dedupKey' : 'not found in library page' };
        if (found) {
          const x = await api.itemExt(found.mediaKey);
          c.recheckSeesShared = x.albums ? x.albums.some((al) => al.isShared) : null;
          c.sourceCode = x.sourceCode;
        }
        checks.push(c);
      }
      res.checks = checks;
      const foundN = checks.filter((c) => c.match !== 'not found in library page');
      res.summary = {
        checked: checks.length,
        matchedByMediaKey: checks.filter((c) => c.match === 'mediaKey').length,
        matchedByDedupKey: checks.filter((c) => c.match === 'dedupKey').length,
        notFound: checks.length - foundN.length,
        recheckSeesSharedTrue: foundN.filter((c) => c.recheckSeesShared === true).length,
        recheckSeesSharedFalse: foundN.filter((c) => c.recheckSeesShared === false).length,
        recheckSeesSharedNull: foundN.filter((c) => c.recheckSeesShared == null).length,
      };
      log(`probe sharedKeyCheck: ${JSON.stringify(res.summary)}`);
      if (!foundN.length) log('could not verify shared-album key matching: no owned items found in the first shared album');
      else if (foundN.some((c) => c.recheckSeesShared !== true)) log('WARNING: live re-check cannot see shared-album membership; do not trash until fixed');
      else log('shared-album key matching verified on the sampled items');
      return res;
    });
    await step('downloadZip', async () => {
      const two = items.filter((i) => i.mediaKey).slice(0, 5);
      const sizes = [];
      for (const i of two) { const x = await api.itemExt(i.mediaKey); sizes.push({ mediaKey: i.mediaKey, size: x.size ?? Infinity }); }
      const pick2 = sizes.sort((a, b) => a.size - b.size).slice(0, 2).map((x) => x.mediaKey);
      if (!pick2.length) return 'no library items to test with';
      const tk = await api.zipToken(pick2);
      const res = { tokenOk: !!tk.token, fileName: null, downloadUrlPresent: false, downloadSize: null };
      if (!tk.token) return res;
      const z = await pollZip(tk.token, 120000);
      if (z) { res.fileName = z.fileName || null; res.downloadUrlPresent = !!z.downloadUrl; res.downloadSize = z.downloadSize ?? null; }
      else res.note = 'no download URL within 2 minutes';
      return res;
    });
    await step('F2A0H', async () => { const p = await api.links(null); return { raw: p.raw, parsed: p.items.slice(0, 5) }; });
    console.log('[gphotos-immich-prune] probe', out);
    download('probe.json', out);
    log('probe written to the console and probe.json (contains your filenames: do not share it unreviewed). Compare dedupKeyDecoding with a known Immich checksum.');
  }

  // ---------- trash from plan ----------
  let plan = null;
  async function loadPlan(file) {
    plan = null;
    ui.confirm.disabled = true;
    const p = JSON.parse(await file.text());
    const t = readTokens();
    await ensureAccount(t);
    if (!p || p.version !== 1 || (p.kind !== undefined && p.kind !== 'trash') || !Array.isArray(p.items) || !p.account || !p.createdMs) throw new Error('not a valid plan.json');
    if (nowMs() - p.createdMs > PLAN_MAX_AGE_MS) throw new Error('plan is older than 7 days; run `match` again');
    if (p.account !== t.account) throw new Error('plan is for a different Google account; refusing');
    plan = p;
    const done = new Set((await idbAll('trashlog')).map((x) => x.mediaKey));
    plan.pending = p.items.filter((i) => !done.has(i.mediaKey));
    ui.confirm.disabled = false;
    log(`plan loaded: ${p.items.length} items (${plan.pending.length} not yet processed). First 20 files:`);
    plan.pending.slice(0, 20).forEach((i) => log('  ' + i.fileName));
    log('Trashing also takes items out of their Google albums. To copy albums to Immich, run "Export albums" first.');
    log('Type the number of items to trash in the confirm box, then press "Start trash".');
  }

  function trashTarget() {
    const n = parseInt(ui.firstN.value, 10);
    return n > 0 ? Math.min(n, plan.pending.length) : plan.pending.length;
  }

  async function recheck(item) {
    let x;
    try { x = await api.itemExt(item.mediaKey); }
    catch (e) { if (e instanceof RpcRejected) return 'recheck rejected'; throw e; }
    if (!x.dedupKey || x.dedupKey !== item.dedupKey) return 'dedupKey changed';
    if (!x.fileName || x.fileName !== item.fileName) return 'filename changed';
    if (x.sourceCode == null) return 'owner unknown';
    if (x.sourceCode === 3 || x.sourceCode === 4) return 'not owned';
    if (x.albums && x.albums.some((a) => a.isShared)) return 'in shared album';
    return null;
  }

  async function doTrash() {
    if (!plan) throw new Error('load a plan first');
    const n = trashTarget();
    if (String(ui.confirm.value).trim() !== String(n)) throw new Error(`type ${n} in the confirm box to proceed`);
    const t = readTokens();
    await ensureAccount(t);
    if (t.account !== plan.account) throw new Error('account changed since the plan was loaded');
    const todo = plan.pending.slice(0, n);
    log(`trashing ${todo.length} item(s) in batches of up to ${TRASH_BATCH}; items go to Google Trash only`);
    let ok = 0, skipped = 0, failed = 0;
    const processed = new Set();
    try {
      for (let i = 0; i < todo.length; i += TRASH_BATCH) {
        checkStop();
        const batch = todo.slice(i, i + TRASH_BATCH);
        const go = [];
        const entries = [];
        for (const it of batch) {
          const why = await recheck(it);
          if (why) { skipped++; entries.push(logEntry(it, 'skipped', why)); } else go.push(it);
        }
        if (go.length) {
          try {
            await api.trash(go.map((g) => g.dedupKey));
            go.forEach((g) => { ok++; entries.push(logEntry(g, 'trashed')); });
          } catch (e) {
            if (!(e instanceof RpcRejected)) throw e;
            for (const g of go) {
              try { await api.trash([g.dedupKey]); ok++; entries.push(logEntry(g, 'trashed')); }
              catch (e2) { if (!(e2 instanceof RpcRejected)) throw e2; failed++; entries.push(logEntry(g, 'failed', e2.message)); }
            }
          }
        }
        await idbPutMany('trashlog', entries);
        entries.forEach((e) => processed.add(e.mediaKey));
        setStatus(`trash: ${Math.min(i + TRASH_BATCH, todo.length)}/${todo.length} (trashed ${ok}, skipped ${skipped}, failed ${failed})`);
      }
    } finally {
      plan.pending = plan.pending.filter((x) => !processed.has(x.mediaKey));
    }
    log(`trash run finished: trashed ${ok}, skipped ${skipped}, failed ${failed}. Trash is recoverable for 60 days; nothing was emptied.`);
    await downloadTrashLog();
  }
  const logEntry = (it, status, reason) => ({ mediaKey: it.mediaKey, dedupKey: it.dedupKey, fileName: it.fileName, status, reason: reason || null, at: new Date().toISOString() });
  async function downloadTrashLog() {
    download('trash-log.json', { version: VERSION, account: plan ? plan.account : null, planHash: plan ? plan.inventoryHash : null, entries: await idbAll('trashlog') });
  }

  // ---------- download from plan (creates Google zips; changes nothing in the library) ----------
  let dlPlan = null;
  async function loadDownloadPlan(file) {
    dlPlan = null;
    const p = JSON.parse(await file.text());
    const t = readTokens();
    await ensureAccount(t);
    if (!p || p.version !== 1 || p.kind !== 'download' || !Array.isArray(p.downloads) || !p.account || !p.createdMs) throw new Error('not a valid download-plan.json');
    if (p.account !== t.account) throw new Error('plan is for a different Google account; refusing');
    dlPlan = p;
    const age = Math.round((nowMs() - p.createdMs) / 3600000);
    const gb = (p.downloads.reduce((a, i) => a + (i.size || 0), 0) / 1024 ** 3).toFixed(2);
    log(`download plan loaded: ${p.downloads.length} items, ${gb} GB, plan is ${age} h old, ${chunkPlan(p.downloads, dlZipBytes()).length} zip(s) at the current size`);
  }
  const dlZipBytes = () => Math.max(0.05, parseFloat(ui.zipGB.value) || 2) * 1024 ** 3;
  function chunkPlan(items, maxBytes) {
    const chunks = [];
    let cur = [], bytes = 0;
    for (const it of items) {
      const sz = it.size == null ? DL_UNKNOWN_SIZE : it.size;
      if (cur.length && (bytes + sz > maxBytes || cur.length >= DL_MAX_ITEMS)) { chunks.push(cur); cur = []; bytes = 0; }
      cur.push(it); bytes += sz;
    }
    if (cur.length) chunks.push(cur);
    return chunks;
  }
  async function interruptibleSleep(ms) {
    const end = nowMs() + ms;
    while (nowMs() < end) { checkStop(); await sleep(Math.min(500, Math.max(0, end - nowMs()))); }
  }
  async function pollZip(token, giveUpMs) {
    const end = nowMs() + giveUpMs;
    for (;;) {
      const z = await api.zipStatus(token);
      if (z.downloadUrl) return z;
      if (nowMs() >= end) return null;
      await interruptibleSleep(DL_POLL_MS);
    }
  }
  async function doDownloadPlan() {
    if (!dlPlan) throw new Error('load a download plan first');
    const t = readTokens();
    await ensureAccount(t);
    if (t.account !== dlPlan.account) throw new Error('account changed since the plan was loaded');
    const chunks = chunkPlan(dlPlan.downloads, dlZipBytes());
    const pilot = parseInt(ui.dlFirstN.value, 10);
    const last = pilot > 0 ? Math.min(pilot, chunks.length) : chunks.length;
    const mk = `dl:${dlPlan.createdMs}`;
    const prog = (await metaGet(mk)) || { done: [] };
    const doneSet = new Set(prog.done);
    const entries = [];
    log(`downloading ${last} of ${chunks.length} zip(s); ${doneSet.size} already done. Download only creates a zip; nothing in Google changes.`);
    try {
      let started = false;
      for (let i = 0; i < last; i++) {
        checkStop();
        if (doneSet.has(i)) continue;
        if (started) { log(`waiting ${DL_GAP_MS / 1000}s before the next zip`); await interruptibleSleep(DL_GAP_MS); }
        started = true;
        const keys = chunks[i].map((x) => x.mediaKey);
        const e = { chunk: i, mediaKeys: keys, fileName: null, size: null, status: 'pending' };
        entries.push(e);
        setStatus(`download: zip ${i + 1}/${chunks.length}, ${keys.length} items`);
        const tk = await api.zipToken(keys);
        if (!tk.token) { e.status = 'no token'; log(`zip ${i + 1}/${chunks.length}: Google returned no token; skipped`); continue; }
        const z = await pollZip(tk.token, DL_GIVE_UP_MS);
        if (!z) { e.status = 'timeout'; log(`zip ${i + 1}/${chunks.length}: not ready after 15 min; left not-done, continuing`); continue; }
        e.fileName = z.fileName || null; e.size = z.downloadSize ?? null;
        const fr = document.createElement('iframe');
        fr.style.display = 'none';
        fr.src = z.downloadUrl;
        document.body.appendChild(fr);
        setTimeout(() => fr.remove(), 10 * 60 * 1000);
        e.status = 'triggered';
        doneSet.add(i);
        await metaSet(mk, { done: [...doneSet] });
        log(`zip ${i + 1}/${chunks.length}: ${keys.length} items, ${e.fileName || '?'} (${e.size != null ? (e.size / 1024 ** 3).toFixed(2) + ' GB' : 'size unknown'}); download triggered`);
      }
    } finally {
      if (entries.length) download('download-log.json', { version: VERSION, planCreatedMs: dlPlan.createdMs, account: dlPlan.account, chunks: entries });
    }
    log('download run finished. Check the browser download folder; import the zips with your own importer.');
  }

  // ---------- download ----------
  function download(name, obj) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 1)], { type: 'application/json' }));
    const a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  // ---------- UI ----------
  const ui = {};
  function log(msg) {
    const line = `${new Date().toLocaleTimeString()} ${msg}`;
    console.log('[gphotos-immich-prune]', msg);
    if (ui.log) { ui.log.value += line + '\n'; ui.log.scrollTop = ui.log.scrollHeight; if (ui.log.value.length > 60000) ui.log.value = ui.log.value.slice(-30000); }
  }
  function setStatus(s) { if (ui.status) ui.status.textContent = s; }

  async function run(fn) {
    if (busy) { log('already running'); return; }
    busy = true; stopRequested = false;
    ui.root.querySelectorAll('button[data-run]').forEach((b) => (b.disabled = true));
    try { await fn(); setStatus('idle'); }
    catch (e) {
      if (e instanceof Stopped) { setStatus('stopped; progress is saved, press the button again to resume'); log('stopped'); }
      else if (e instanceof AuthError) { setStatus('PAUSED: reload this tab, then press the button again'); log(`session problem: ${e.message}. Reload the tab; progress is saved and resumes from the cursor.`); }
      else { setStatus('error'); log(`error: ${e.message}`); console.error(e); }
    } finally {
      busy = false;
      ui.root.querySelectorAll('button[data-run]').forEach((b) => (b.disabled = false));
    }
  }

  function el(tag, props, ...kids) {
    const e = Object.assign(document.createElement(tag), props || {});
    kids.forEach((k) => e.append(k));
    return e;
  }

  function buildUI() {
    const css = 'position:fixed;right:12px;bottom:12px;z-index:2147483647;width:380px;background:#1e1f24;color:#e8e8e8;font:12px/1.4 system-ui,sans-serif;border:1px solid #555;border-radius:8px;padding:8px;box-shadow:0 4px 16px #0008';
    ui.root = el('div', { style: css });
    const input = (ph, w) => el('input', { placeholder: ph, style: `width:${w}px;margin-right:4px;background:#2b2d33;color:#eee;border:1px solid #555;border-radius:4px;padding:2px 4px` });
    const btn = (label, fn, runGuard = true) => {
      const b = el('button', { textContent: label, style: 'margin:2px 4px 2px 0;padding:3px 8px;cursor:pointer' });
      if (runGuard) b.dataset.run = '1';
      b.onclick = fn; return b;
    };
    const head = el('div', { style: 'display:flex;justify-content:space-between;font-weight:600' }, el('span', { textContent: 'gphotos-immich-prune' }));
    const body = el('div');
    const tog = el('button', { textContent: '_', style: 'cursor:pointer' });
    tog.onclick = () => { body.style.display = body.style.display === 'none' ? '' : 'none'; };
    head.append(tog);
    ui.year = input('year', 50); ui.from = input('from YYYY-MM-DD', 100); ui.to = input('to YYYY-MM-DD', 100);
    ui.status = el('div', { textContent: 'idle', style: 'margin:4px 0;color:#9cf' });
    ui.log = el('textarea', { readOnly: true, style: 'width:100%;height:150px;box-sizing:border-box;background:#111;color:#cfc;font:11px monospace' });
    ui.file = el('input', { type: 'file', accept: '.json' });
    ui.file.onchange = () => ui.file.files[0] && loadPlan(ui.file.files[0]).catch((e) => { plan = null; log(`plan refused: ${e.message}`); });
    ui.firstN = input('first N only (pilot)', 110);
    ui.dlFile = el('input', { type: 'file', accept: '.json' });
    ui.dlFile.onchange = () => ui.dlFile.files[0] && loadDownloadPlan(ui.dlFile.files[0]).catch((e) => { dlPlan = null; log(`download plan refused: ${e.message}`); });
    ui.zipGB = input('zip size GB', 60); ui.zipGB.value = '2';
    ui.dlFirstN = input('first N zips only (pilot)', 130);
    ui.confirm = input('type count to confirm', 120); ui.confirm.disabled = true;
    body.append(
      el('div', {}, 'Scope (blank = all): ', ui.year, ui.from, ui.to),
      el('div', {}, btn('Probe', () => run(doProbe)), btn('Export', () => run(doExport)), btn('Export albums', () => run(doExportAlbums)),
        btn('Stop', () => { stopRequested = true; }, false),
        btn('Reset saved progress', async () => { if (!busy && confirm('Delete all saved export/trash progress in this browser?')) { for (const s of ['records', 'shared', 'meta', 'trashlog']) await idbClear(s); log('saved progress cleared'); } }, false)),
      el('div', { style: 'margin-top:6px' }, 'Trash plan: ', ui.file),
      el('div', {}, ui.firstN, ui.confirm, btn('Start trash', () => run(doTrash)), btn('Download log', () => downloadTrashLog(), false)),
      el('div', { style: 'margin-top:6px' }, 'Download plan: ', ui.dlFile),
      el('div', {}, 'zip GB ', ui.zipGB, ui.dlFirstN, btn('Start download', () => run(doDownloadPlan))),
      ui.status, ui.log);
    ui.root.append(head, body);
    document.body.append(ui.root);
    log('ready. Probe, Export and Export albums are read-only; Download only creates a zip; "Start trash" is the only action that changes Google (moves to Trash).');
  }

  buildUI();
})();
