// ==UserScript==
// @name         gphotos-immich-prune
// @namespace    https://github.com/nathanrcast/gphotos-immich-prune
// @version      0.10.0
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
  const LISTING_MAX_AGE_MS = 7 * 24 * 3600 * 1000;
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
  const DB_NAME = 'gphotos-immich-prune';
  const TRASH_ACTION = 1; // XwAOJf action 1 = move to Trash. Nothing else is ever sent.

  // ---------- utils ----------
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const jitter = () => sleep(JITTER_MIN + Math.random() * (JITTER_MAX - JITTER_MIN));
  const nowMs = () => Date.now();

  class AuthError extends Error {}
  // Assumed to be gRPC status codes (unverified): only these say a write was not done.
  const NOT_DONE_CODES = new Set([3, 5, 7, 9, 16]);
  class RpcRejected extends Error {
    constructor(rpcid, code) { super(`${rpcid} rejected (${code})`); this.rpcid = rpcid; this.code = code; }
    get notDone() { return NOT_DONE_CODES.has(this.code); }
  }
  // Some browser errors have a name and no message.
  const describe = (e) => [e.name !== 'Error' && e.name, e.message].filter(Boolean).join(': ');
  class Stopped extends Error {}
  // A write that may or may not have happened.
  class Unclear extends Error {
    constructor(why, attempt) { super(why); this.attempt = attempt; }
  }
  class AccountChanged extends AuthError {}

  let stopRequested = false;
  let busy = false;
  let pinned; // Google account of the running job; undefined between jobs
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

  function onPinnedAccount(t) {
    if (pinned === undefined || t.account !== pinned) {
      showAccount();
      throw new AccountChanged('the Google account in this tab changed; nothing more was sent');
    }
    return t;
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
  // Reads retry anything. XwAOJf retries only a clear "not done" (429, refused session);
  // any other missing or unreadable answer throws Unclear, and the caller re-checks first.
  async function rpc(rpcid, payload, { first = 1, sending } = {}) {
    const write = rpcid === 'XwAOJf';
    let tokens = onPinnedAccount(readTokens());
    let authRetried = false;
    for (let attempt = first; attempt <= MAX_ATTEMPTS; attempt++) {
      checkStop();
      await jitter();
      onPinnedAccount(readTokens());
      if (sending) {
        await sending();
        onPinnedAccount(readTokens());
      }
      const retry = async (why) => {
        if (write) throw new Unclear(why, attempt);
        await backoff(rpcid, attempt, why);
      };
      let res;
      try {
        res = await rpcOnce(rpcid, payload, tokens);
      } catch (e) {
        if (e.name === 'AuthError') throw e;
        await retry(`network: ${e.message}`);
        continue;
      }
      if (res.status === 429) {
        await backoff(rpcid, attempt, `HTTP ${res.status}`);
        continue;
      }
      if (res.status >= 500) {
        await retry(`HTTP ${res.status}`);
        continue;
      }
      if (res.status === 400 || res.status === 401 || res.status === 403) {
        if (!authRetried) {
          authRetried = true;
          log(`HTTP ${res.status} on ${rpcid}: re-reading session tokens`);
          tokens = onPinnedAccount(readTokens());
          continue;
        }
        throw new AuthError(`HTTP ${res.status} after re-reading tokens`);
      }
      if (!res.ok) { await retry(`HTTP ${res.status}`); continue; }
      let text;
      try { text = await res.text(); } catch (e) {
        if (write) throw new Unclear(`reply not read: ${e.message}`, attempt);
        throw e;
      }
      const line = text.split('\n').find((l) => l.includes('wrb.fr'));
      if (!line) {
        if (write) throw new Unclear('no envelope', attempt);
        if (attempt >= 3) throw new AuthError(`no wrb.fr envelope for ${rpcid}; session may have expired`);
        await retry('no envelope');
        continue;
      }
      let env;
      try { env = JSON.parse(line)[0]; } catch (e) { await retry('unparseable'); continue; }
      const payloadStr = env && env[2];
      if (payloadStr === null || payloadStr === undefined || payloadStr === '') {
        const st = env && env[5];
        const code = Array.isArray(st) ? st[0] : st;
        if (typeof code === 'number') throw new RpcRejected(rpcid, code);
        await retry('empty payload');
        continue;
      }
      try { return JSON.parse(payloadStr); } catch (e) {
        if (write) throw new Unclear('unreadable payload', attempt);
        throw e;
      }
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
    trash: (dedupKeys, opts) => rpc('XwAOJf', [null, TRASH_ACTION, dedupKeys, 3], opts),
  };

  // ---------- IndexedDB: one database per Google account ----------
  // v0.4 kept everything in DB_NAME. That database stays in use only for the account it
  // recorded; records are never moved or copied, and its version and stores never change.
  const stores = new Map(); // account -> Promise<store>
  const wrap = (rq) => new Promise((res, rej) => { rq.onsuccess = () => res(rq.result); rq.onerror = () => rej(rq.error); });

  // Opens without a version, so an existing database is never upgraded; aborting the
  // upgrade of a missing one means it is not created.
  function openOldDb() {
    return new Promise((resolve, reject) => {
      const rq = indexedDB.open(DB_NAME);
      let missing = false;
      rq.onupgradeneeded = () => { missing = true; rq.transaction.abort(); };
      rq.onsuccess = () => resolve(rq.result);
      rq.onerror = (ev) => {
        if (!missing) return reject(rq.error);
        ev.preventDefault();
        resolve(null);
      };
    });
  }

  function openNamedDb(name) {
    const rq = indexedDB.open(name, 1);
    rq.onupgradeneeded = () => {
      const d = rq.result;
      d.createObjectStore('records', { keyPath: 'mediaKey' });
      d.createObjectStore('shared', { keyPath: 'k' });
      d.createObjectStore('meta', { keyPath: 'k' });
      d.createObjectStore('trashlog', { keyPath: 'mediaKey' });
    };
    return wrap(rq);
  }

  async function openAccountDb(account) {
    const old = await openOldDb();
    if (old) {
      const read = (store) => old.transaction(store).objectStore(store);
      const owner = await wrap(read('meta').get('account'));
      if (owner && owner.v === account) return old;
      if (!owner && ((await wrap(read('records').getAll())).length || (await wrap(read('trashlog').getAll())).length)) {
        log('old saved progress has no Google account recorded; leaving it untouched and starting a separate one');
      }
      old.close();
    }
    const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(account))));
    return openNamedDb(`${DB_NAME}:${hash.slice(0, 8).map((x) => x.toString(16).padStart(2, '0')).join('')}`);
  }

  // trashed is final; unknown gives way only to trashed.
  const rank = (e) => (e && { trashed: 2, unknown: 1 }[e.status]) || 0;

  function makeStore(d, account) {
    const os = (store, mode) => d.transaction(store, mode).objectStore(store);
    // Resolves with what fn returned once the transaction has committed.
    const write = (names, fn) => new Promise((res, rej) => {
      const tx = d.transaction(names, 'readwrite');
      const out = fn(tx);
      tx.oncomplete = () => res(out);
      // not onerror: tx.error is not set yet there, and abort always follows
      tx.onabort = () => rej(tx.error || new Error('saving progress was aborted'));
    });
    // Reads and writes each trash-log entry inside one transaction, so two tabs cannot interleave.
    const onLogged = (keys, fn) => write('trashlog', (tx) => {
      const o = tx.objectStore('trashlog');
      const out = [];
      keys.forEach((key, i) => {
        const rq = o.get(key);
        rq.onsuccess = () => { out[i] = fn(o, rq.result, i); };
      });
      return out;
    });
    const s = {
      account,
      get: (store, key) => wrap(os(store).get(key)),
      all: (store) => wrap(os(store).getAll()),
      putMany: (store, vals) => write(store, (tx) => {
        const o = tx.objectStore(store);
        vals.forEach((v) => o.put(v));
      }),
      clear: (store) => wrap(os(store, 'readwrite').clear()),
      // Marks a listing finished and drops the records it no longer found, together.
      listingDone: (k, v, gone) => write(['records', 'meta'], (tx) => {
        gone.forEach((key) => tx.objectStore('records').delete(key));
        tx.objectStore('meta').put({ k, v });
      }),
      metaGet: async (k) => { const r = await s.get('meta', k); return r ? r.v : undefined; },
      metaSet: (k, v) => s.putMany('meta', [{ k, v }]),
      // Another tab may rebuild the shared-album index at any time: these three are atomic.
      sharedRestart: (st) => write(['shared', 'meta'], (tx) => {
        tx.objectStore('shared').clear();
        tx.objectStore('meta').put({ k: 'shared', v: st });
      }),
      sharedSave: async (st) => {
        let replaced = false;
        try {
          await write('meta', (tx) => {
            const o = tx.objectStore('meta');
            const rq = o.get('shared');
            rq.onsuccess = () => {
              replaced = rq.result?.v.startedAt !== st.startedAt;
              if (replaced) tx.abort();
              else o.put({ k: 'shared', v: st });
            };
          });
        } catch (e) {
          if (replaced) throw new Error('another tab replaced the shared-album index; press Export again');
          throw e;
        }
      },
      sharedRead: async () => {
        const tx = d.transaction(['meta', 'shared']);
        const [st, keys] = await Promise.all([wrap(tx.objectStore('meta').get('shared')), wrap(tx.objectStore('shared').getAll())]);
        return { done: !!st?.v.done, failed: !!st?.v.failed, keys: new Set(keys.map((x) => x.k)) };
      },
      // Returns the entry the log holds for each key afterwards.
      logSave: (entries) => onLogged(entries.map((e) => e.mediaKey), (o, cur, i) => {
        if (rank(entries[i]) < rank(cur)) return cur;
        o.put(entries[i]);
        return entries[i];
      }),
      // Written before a send; returns what logRetract needs if nothing turns out to be done.
      logMark: (marks) => onLogged(marks.map((e) => e.mediaKey), (o, prev, i) => {
        if (rank(marks[i]) < rank(prev)) return null;
        o.put(marks[i]);
        return { mark: marks[i], prev };
      }),
      logRetract: (undo) => onLogged(undo.map((u) => u.mark.mediaKey), (o, cur, i) => {
        const { mark, prev } = undo[i];
        if (!cur || cur.status !== mark.status || cur.at !== mark.at || cur.reason !== mark.reason) return;
        if (prev) o.put(prev);
        else o.delete(mark.mediaKey);
      }),
      // Empties the database in one transaction, unless the log holds something not in `seen`.
      reset: async (seen) => {
        const known = new Set(seen.map((e) => JSON.stringify(e)));
        let grew = false;
        try {
          await write(['records', 'shared', 'meta', 'trashlog'], (tx) => {
            const rq = tx.objectStore('trashlog').getAll();
            rq.onsuccess = () => {
              grew = rq.result.some((e) => !known.has(JSON.stringify(e)));
              if (grew) { tx.abort(); return; }
              for (const name of ['records', 'shared', 'meta', 'trashlog']) tx.objectStore(name).clear();
              tx.objectStore('meta').put({ k: 'account', v: account });
            };
          });
        } catch (e) {
          if (grew) throw new Error('the trash log grew during the reset; nothing was deleted, press Reset again');
          throw e;
        }
      },
    };
    return s;
  }

  // A store is bound to one account for its whole life; a job keeps the one it started with.
  async function storeFor(account) {
    showAccount();
    if (!account) throw new Error('cannot read the Google account id; reload the tab');
    if (!stores.has(account)) {
      const p = openAccountDb(account).then((d) => makeStore(d, account));
      p.catch(() => stores.delete(account));
      stores.set(account, p);
    }
    return stores.get(account);
  }

  async function ensureAccount(t) {
    const s = await storeFor(t.account);
    const saved = await s.metaGet('account');
    if (saved === undefined) await s.metaSet('account', t.account);
    else if (saved !== t.account) throw new Error('saved progress belongs to another Google account; nothing was changed');
    return s;
  }

  async function doReset() {
    const s = await ensureAccount({ account: pinned });
    if (!confirm(`Delete the saved export/trash progress of ${s.account} in this browser?`)) return;
    let saved = [];
    if ((await s.all('trashlog')).length) {
      const file = await downloadTrashLog(s);
      saved = file.entries;
      if (!confirm(`Trash log with ${saved.length} entries sent to your downloads as ${file.name}. Check that you have that file: the saved log is deleted next. Cancel keeps everything.`)) {
        log('reset cancelled; nothing was deleted');
        return;
      }
    }
    await s.reset(saved);
    log('saved progress of this account cleared');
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
  async function runShared(s) {
    let st = await s.metaGet('shared');
    // no startedAt: built by v0.7 or earlier, which accepted partial reads
    if (!st || st.failed || typeof st.startedAt !== 'number' || !(nowMs() - (st.done ? st.finishedAt : st.startedAt) <= SHARED_MAX_AGE_MS)) {
      st = { startedAt: nowMs(), albums: [], albumsPageId: null, albumsDone: false, linksPageId: null, linksDone: false, links: [], idx: 0, cursor: null, seen: [], linkIdx: 0, done: false, failed: false };
      await s.sharedRestart(st);
    }
    if (st.done) { log('shared-album index is fresh; reusing it'); return st; }
    log('indexing shared albums and shared links');
    const save = () => s.sharedSave(st);
    const keyed = (items, what) => {
      const ok = items.filter((x) => x.mediaKey);
      if (ok.length < items.length) { st.failed = true; log(`${what} without a mediaKey: membership is unknown`); }
      return ok;
    };
    while (!st.albumsDone) {
      const p = await api.albums(st.albumsPageId);
      st.albums.push(...keyed(p.items, 'album entry'));
      st.albumsPageId = p.nextPageId || null;
      st.albumsDone = !p.nextPageId;
      await save();
      log(`albums listed: ${st.albums.length}`);
    }
    while (!st.linksDone) {
      const p = await api.links(st.linksPageId);
      st.links.push(...keyed(p.items, 'shared link'));
      st.linksPageId = p.nextPageId || null;
      st.linksDone = !p.nextPageId;
      await save();
    }
    const byKey = new Map(st.albums.map((a) => [a.mediaKey, a]));
    const targets = st.albums.filter((a) => a.isShared).map((a) => ({ key: a.mediaKey, title: a.title, authKey: a.authKey, itemCount: a.itemCount, mustWork: true }));
    for (const l of st.links) {
      if (!targets.some((t) => t.key === l.mediaKey)) targets.push({ key: l.mediaKey, title: byKey.get(l.mediaKey)?.title, authKey: null, itemCount: byKey.get(l.mediaKey)?.itemCount, mustWork: byKey.has(l.mediaKey) });
    }
    st.targets = targets;
    while (st.idx < targets.length) {
      const t = targets[st.idx];
      const name = t.title ? `"${t.title}"` : `${t.key.slice(0, 8)}...`;
      await s.putMany('shared', [{ k: t.key }]);
      try {
        for (;;) {
          const p = await api.albumItems(t.key, st.cursor, t.authKey);
          keyed(p.items, 'shared album item');
          // album items have their own mediaKeys: only the dedupKey ties one to the library
          if (p.items.some((i) => !i.dedupKey)) { st.failed = true; log(`item without a dedupKey in shared album ${name}: membership is unknown`); }
          await s.putMany('shared', p.items.flatMap((i) => [i.mediaKey, i.dedupKey].filter(Boolean).map((k) => ({ k }))));
          st.seen = [...new Set([...st.seen, ...p.items.map((i) => i.mediaKey)])];
          st.cursor = p.nextPageId || null;
          await save();
          if (!st.cursor) break;
        }
        // a link to an album that is not listed has no count to check against
        if (t.mustWork && !(Number.isFinite(t.itemCount) && st.seen.length >= t.itemCount)) {
          st.failed = true;
          log(`shared album ${name}: Google says ${t.itemCount} items, read ${st.seen.length}`);
        }
      } catch (e) {
        // only an invalid or unknown id on the first page says the link is not an album
        if (e instanceof RpcRejected && !t.mustWork && !st.cursor && (e.code === 3 || e.code === 5)) { log(`link key ${t.key.slice(0, 8)}... is not an album; kept as a shared item key`); st.cursor = null; }
        else if (e instanceof RpcRejected) { st.failed = true; log(`shared album ${name} could not be read: ${e.message}`); st.cursor = null; }
        else throw e;
      }
      st.idx++;
      st.seen = [];
      await save();
      log(`shared sources scanned: ${st.idx}/${targets.length}`);
    }
    st.done = true;
    st.finishedAt = nowMs();
    await save();
    log(st.failed ? 'shared-album index INCOMPLETE' : 'shared-album index complete');
    return st;
  }

  // ---------- library listing (resumable) ----------
  async function runListing(s, scope) {
    const mk = `list:${scope.key}`;
    const fresh = { pageId: null, ts: scope.hi + 2 * 86400000, done: false, n: 0 };
    let st = (await s.metaGet(mk)) || fresh;
    if (st.done) {
      // no finishedAt: listed by v0.8 or earlier
      if (nowMs() - st.finishedAt <= LISTING_MAX_AGE_MS) { log(`listing for ${scope.key} already done (${st.n} items)`); return; }
      log(`listing for ${scope.key} is older than 7 days or of unknown age; listing it again`);
      // only what the scope held before this listing began can be dropped by it
      st = { ...fresh, stale: (await s.all('records')).filter((r) => inScope(r, scope)).map((r) => r.mediaKey) };
    }
    const lowTs = scope.lo - 2 * 86400000;
    log(st.n ? `resuming listing at ${new Date(st.ts).toISOString().slice(0, 10)} (${st.n} items so far)` : 'listing library');
    const emptyPages = new Set();
    for (;;) {
      const p = await api.library(st.pageId, st.ts, 500);
      if (!p.items.length && !p.nextPageId) break;
      if (!p.items.length && emptyPages.add(st.pageId).has(p.nextPageId)) throw new Error('Google repeated a page; listing is not advancing');
      const recs = p.items.filter((r) => r.mediaKey && r.timestamp != null && r.timestamp >= lowTs).map((r) => {
        r.infoDone = false; return r;
      });
      const have = new Set((await Promise.all(recs.map((r) => s.get('records', r.mediaKey)))).filter(Boolean).map((r) => r.mediaKey));
      await s.putMany('records', recs.filter((r) => !have.has(r.mediaKey)));
      const listed = new Set(p.items.map((r) => r.mediaKey));
      if (st.stale) st.stale = st.stale.filter((k) => !listed.has(k));
      st.n += recs.length;
      st.pageId = p.nextPageId || null;
      st.ts = p.lastTs ? p.lastTs - 1 : st.ts;
      const oldest = p.items.reduce((m, r) => Math.min(m, r.timestamp ?? Infinity), Infinity);
      if (oldest < lowTs || (!p.nextPageId && !p.lastTs)) break;
      await s.metaSet(mk, st);
      setStatus(`listing: ${st.n} items, now at ${new Date(st.ts).toISOString().slice(0, 10)}`);
    }
    const { stale: gone = [], ...rest } = st;
    await s.listingDone(mk, { ...rest, done: true, finishedAt: nowMs() }, gone);
    log(`listing done: ${st.n} items${gone.length ? `; dropped ${gone.length} that Google no longer lists` : ''}`);
  }

  // ---------- filename / size / quality (batch, else per-item) ----------
  async function runInfo(s, scope) {
    const all = (await s.all('records')).filter((r) => inScope(r, scope) && !r.infoDone);
    if (!all.length) { log('file info already complete'); return; }
    let mode = (await s.metaGet('infoMode2')) || 'batch';
    log(`file info for ${all.length} items (mode ${mode})`);
    let done = 0;
    let misses = 0;
    const retry = [];
    const infoItem = async (r) => {
      try {
        const x = await api.itemExt(r.mediaKey);
        Object.assign(r, pick(x), { infoDone: true });
        await s.putMany('records', [r]);
      } catch (e) {
        if (!(e instanceof RpcRejected)) throw e;
        log(`item info rejected for ${r.mediaKey.slice(0, 8)}...; left without a filename (will be kept)`);
        r.infoDone = true; r.infoFailed = true;
        await s.putMany('records', [r]);
      }
    };
    for (let i = 0; i < all.length;) {
      checkStop();
      if (mode === 'batch') {
        const chunk = all.slice(i, i + INFO_BATCH);
        const res = await api.bulkInfo(chunk.map((r) => r.mediaKey));
        const by = new Map(res.items.map((x) => [x.mediaKey, x]));
        const got = chunk.filter((r) => by.get(r.mediaKey) && by.get(r.mediaKey).fileName);
        misses = got.length ? 0 : misses + 1;
        if (misses >= 3) {
          log('batch info EWgK9e returned no fileName 3 times in a row; falling back to per-item fDcn4b (slow, run overnight)');
          mode = 'item'; await s.metaSet('infoMode2', mode);
          continue;
        }
        retry.push(...chunk.filter((r) => !got.includes(r)));
        got.forEach((r) => Object.assign(r, pick(by.get(r.mediaKey)), { infoDone: true }));
        await s.putMany('records', got);
        i += chunk.length; done += got.length;
      } else {
        const r = all[i];
        await infoItem(r);
        i++; done++;
      }
      await s.metaSet(`info:${scope.key}`, { cursor: i });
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
    const s = await ensureAccount(t);
    await runListing(s, scope);
    await runShared(s);
    // read now: by the end of runInfo another tab may have emptied the index
    const shared = await s.sharedRead();
    await runInfo(s, scope);
    const recs = (await s.all('records')).filter((r) => inScope(r, scope));
    const years = new Map();
    for (const r of recs) {
      const out = {
        mediaKey: r.mediaKey, dedupKey: r.dedupKey, timestamp: r.timestamp, tzOffset: r.tzOffset,
        width: r.width, height: r.height, duration: r.duration, fileName: r.fileName || null, size: r.size ?? null,
        takesUpSpace: r.takesUpSpace ?? null, isOwned: r.isOwned, isLivePhoto: r.isLivePhoto,
        isOriginalQuality: r.isOriginalQuality ?? null,
        inSharedAlbum: shared.failed || !shared.done ? null : (shared.keys.has(r.mediaKey) || shared.keys.has(r.dedupKey)),
      };
      const y = yearOf(r);
      if (!years.has(y)) years.set(y, []);
      years.get(y).push(out);
    }
    for (const [y, records] of [...years].sort((a, b) => a[0] - b[0])) {
      download(`google-inventory-${fileTag(t.account)}-${y}.json`, { version: VERSION, tool: 'gphotos-immich-prune', account: t.account,
        exportedAt: new Date().toISOString(), scope: { year: scope.year, from: scope.from, to: scope.to },
        count: records.length, records });
    }
    log(`export finished: ${recs.length} items in ${years.size} file(s). Compare the count with Google's for that year.`);
    if (shared.failed || !shared.done) log('WARNING: the shared-album index is not complete, so album membership is unknown and `match` will keep every item of this export. Press Export again to rebuild it. If this repeats, the album named above is the cause.');
  }

  // ---------- album export (read-only) ----------
  async function doExportAlbums() {
    const t = readTokens();
    const s = await ensureAccount(t);
    let st = await s.metaGet('albumExport');
    if (!st || nowMs() - st.startedAt > ALBUM_RESUME_MS) st = { startedAt: nowMs(), albums: null, idx: 0 };
    if (!st.albums) {
      const all = await listAll(api.albums);
      const links = new Set((await listAll(api.links)).map((l) => l.mediaKey));
      st.albums = all.filter((a) => !a.isShared && !links.has(a.mediaKey));
      await s.metaSet('albumExport', st);
      log(`${all.length} albums, ${st.albums.length} not shared; shared albums are left out`);
    } else log(`resuming album export at ${st.idx + 1}/${st.albums.length}`);
    const known = new Map((await s.all('records')).filter((r) => r.dedupKey).map((r) => [r.dedupKey, r]));
    for (; st.idx < st.albums.length; st.idx++) {
      const a = st.albums[st.idx];
      setStatus(`albums: ${st.idx + 1}/${st.albums.length}`);
      await s.metaSet(`albumItems:${a.mediaKey}`, await readAlbum(a, known));
      await s.metaSet('albumExport', { ...st, idx: st.idx + 1 });
    }
    const albums = [];
    for (const a of st.albums) {
      const { items, complete } = await s.metaGet(`albumItems:${a.mediaKey}`);
      albums.push({ mediaKey: a.mediaKey, title: a.title || '', isShared: false, itemCount: a.itemCount ?? null, complete, items });
    }
    download(`google-albums-${fileTag(t.account)}.json`, { version: VERSION, tool: 'gphotos-immich-prune', kind: 'albums', account: t.account,
      exportedAt: new Date().toISOString(), count: albums.length, albums });
    await s.metaSet('albumExport', null);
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
    download(`probe-${fileTag(pinned)}.json`, out);
    log('probe written to the console and the downloaded probe file (contains your filenames: do not share it unreviewed). Compare dedupKeyDecoding with a known Immich checksum.');
  }

  // ---------- trash from plan ----------
  let plan = null;
  async function loadPlan(file) {
    plan = null;
    ui.confirm.disabled = true;
    ui.confirm.value = '';
    ui.planOwner.textContent = '';
    const p = JSON.parse(await file.text());
    const t = readTokens();
    const s = await ensureAccount(t);
    if (!p || p.version !== 1 || (p.kind !== undefined && p.kind !== 'trash') || !Array.isArray(p.items) || !p.account || !p.createdMs) throw new Error('not a valid plan.json');
    if (typeof p.immich?.userId !== 'string' || !p.immich.userId) throw new Error('plan has no Immich owner: it was made by an older CLI and may rest on a partner\'s copy. Update the CLI and run `match` again');
    checkPlanAge(p);
    if (p.account !== t.account) throw new Error('plan is for a different Google account; refusing');
    plan = p;
    const entries = await s.all('trashlog');
    const again = new Map(entries.filter((x) => retryable(x, p)).map((x) => [x.mediaKey, x]));
    const done = new Set(entries.filter((x) => x.status !== 'unknown' && !again.has(x.mediaKey)).map((x) => x.mediaKey));
    plan.retry = new Set(again.keys());
    plan.unsure = new Set(entries.filter((x) => x.status === 'unknown').map((x) => x.mediaKey));
    plan.pending = inTurn(p.items.filter((i) => !done.has(i.mediaKey)), plan);
    const unknown = plan.pending.filter((i) => plan.unsure.has(i.mediaKey));
    ui.confirm.disabled = false;
    ui.planOwner.textContent = `Immich account of this plan: ${immichAccount(p)}. ${borrowed(p)}`;
    log(ui.planOwner.textContent);
    log(`plan loaded: ${p.items.length} items (${plan.pending.length} not yet processed). First 20 files:`);
    plan.pending.slice(0, 20).forEach((i) => log('  ' + i.fileName));
    const why = new Map();
    for (const e of plan.pending.map((i) => again.get(i.mediaKey)).filter(Boolean)) {
      const k = `${e.status}: ${e.reason || 'no reason recorded'}`;
      why.set(k, (why.get(k) || 0) + 1);
    }
    if (why.size) log(`${[...why.values()].reduce((a, b) => a + b, 0)} item(s) left out before are tried again, after the new ones and with the same re-check. Before: ${[...why].map(([k, n]) => `${k} (${n})`).join('; ')}`);
    if (unknown.length) {
      log(`${unknown.length} item(s) are unknown: an earlier trash call got no clear answer. Look for them in Google Photos \u2192 Trash. They are not done, and each is re-checked before it is sent again:`);
      unknown.forEach((i) => log('  ' + i.fileName));
    }
    log('Trashing also takes items out of their Google albums. To copy albums to Immich, run "Export albums" first.');
    log(`Check that ${immichAccount(p)} is the right Immich account, type the number of items to trash in the confirm box, then press "Start trash".`);
  }

  function checkPlanAge(p) {
    if (!Number.isFinite(p.createdMs)) throw new Error('plan has no valid creation time; run `match` again');
    if (p.createdMs - nowMs() > 24 * 3600 * 1000) throw new Error('plan is dated in the future; check the clock and run `match` again');
    if (nowMs() - p.createdMs > PLAN_MAX_AGE_MS) throw new Error('plan is older than 7 days; run `match` again');
  }
  const immichAccount = (p) => String(p.immich.userName || `user ${p.immich.userId}`);
  // `owner` names another person whose Immich copy an item rests on.
  function borrowed(p) {
    const by = new Map();
    for (const i of p.items) if (i.owner) by.set(String(i.owner), (by.get(String(i.owner)) || 0) + 1);
    const n = [...by.values()].reduce((a, b) => a + b, 0);
    const who = [...by].map(([name, count]) => `${name}: ${count}`).join(', ');
    return `${n} item(s) rest on another person's copy${n ? ` (${who})` : ''}.`;
  }

  // New items first, then retries, then unknown: what may never pass cannot fill every "first N" pilot.
  function inTurn(items, p) {
    const turn = (i) => (p.unsure.has(i.mediaKey) ? 2 : p.retry.has(i.mediaKey) ? 1 : 0);
    return [...items].sort((a, b) => turn(a) - turn(b));
  }

  // Only a skipped or failed entry older than the plan is tried again; anything unreadable stays done.
  function retryable(e, p) {
    if (e.status !== 'skipped' && e.status !== 'failed') return false;
    const at = Date.parse(e.at);
    // only the form logEntry writes: Date.parse guesses at others
    if (!Number.isFinite(at) || new Date(at).toISOString() !== e.at) return false;
    // planMs is the plan that wrote the entry: its clock may run ahead, so `at` alone would let it retry itself
    return p.createdMs > at && (e.planMs === undefined || (Number.isFinite(e.planMs) && p.createdMs > e.planMs));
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

  // Every write of one run to the trash log; `status` is what the log ended up holding.
  function trashBook(s, p) {
    const status = new Map();
    return {
      status,
      async save(list) {
        const entries = list.map((e) => (e.status === 'skipped' || e.status === 'failed' ? { ...e, planMs: p.createdMs } : e));
        try {
          (await s.logSave(entries)).forEach((e) => status.set(e.mediaKey, e.status));
        } catch (err) {
          log(`could not save the trash log: ${describe(err)}`);
          const n = entries.filter((e) => e.status === 'trashed').length;
          if (n) log(`${n} items were trashed but not logged`);
          const name = `trash-log-unsaved-${fileTag(s.account)}.json`;
          download(name, { version: VERSION, account: s.account, planHash: p.inventoryHash, entries });
          log(`${entries.length} unsaved entries sent to your downloads as ${name}: keep that file. The run is stopped.`);
          throw err;
        }
      },
      // Logged as unknown before the send, so a closed tab or a lost reply leaves a trace.
      async mark(items) {
        try {
          return (await s.logMark(items.map((i) => logEntry(i, 'unknown', 'sent, no reply recorded')))).filter(Boolean);
        } catch (err) {
          log(`could not save the trash log: ${describe(err)}; nothing more was sent`);
          throw err;
        }
      },
      async retract(undo) {
        try { await s.logRetract(undo); }
        catch (err) { log(`could not update the trash log: ${describe(err)}; items that were not sent stay logged as unknown`); }
      },
    };
  }

  // The items that may be sent again after a call without a clear answer.
  async function stillPassing(items) {
    const again = [];
    for (const g of items) {
      const why = await recheck(g);
      if (why) log(`${g.fileName} stays unknown, not sent again: ${why}`);
      else again.push(g);
    }
    return again;
  }

  // Trashes items that have just passed the re-check. After a missing answer they are logged
  // as unknown and re-checked, and only those that pass again are sent again.
  async function trashItems(items, book) {
    let go = items, first = 1;
    while (go.length) {
      let undo;
      try {
        await api.trash(go.map((g) => g.dedupKey), { first, sending: async () => { undo = undo || await book.mark(go); } });
      } catch (e) {
        if (!(e instanceof Unclear)) {
          if (e instanceof RpcRejected && !e.notDone) await book.save(go.map((g) => logEntry(g, 'unknown', `no clear answer: ${e.message}`)));
          else if (undo) await book.retract(undo);
          e.sent = go;
          throw e;
        }
        await book.save(go.map((g) => logEntry(g, 'unknown', `no clear reply: ${e.message}`)));
        if (e.attempt >= MAX_ATTEMPTS) throw new Error(`XwAOJf failed after ${MAX_ATTEMPTS} attempts (${e.message})`);
        await backoff('XwAOJf', e.attempt, e.message);
        first = e.attempt + 1;
        go = await stillPassing(go);
        continue;
      }
      await book.save(go.map((g) => logEntry(g, 'trashed')));
      return;
    }
  }

  async function doTrash() {
    if (!plan) throw new Error('load a plan first');
    const p = plan; // a file picked during the run must not swap it
    checkPlanAge(p);
    const n = trashTarget();
    if (String(ui.confirm.value).trim() !== String(n)) throw new Error(`type ${n} in the confirm box to proceed (Immich account of this plan: ${immichAccount(p)})`);
    const t = readTokens();
    const s = await ensureAccount(t);
    if (t.account !== p.account) throw new Error('account changed since the plan was loaded');
    ui.confirm.value = ''; // one typed count confirms one run
    const todo = p.pending.slice(0, n);
    log(`trashing ${todo.length} item(s) in batches of up to ${TRASH_BATCH}; items go to Google Trash only`);
    const book = trashBook(s, p);
    const count = (status) => [...book.status.values()].filter((v) => v === status).length;
    const tally = () => `trashed ${count('trashed')}, skipped ${count('skipped')}, failed ${count('failed')}, unknown ${count('unknown')}`;
    try {
      for (let i = 0; i < todo.length; i += TRASH_BATCH) {
        checkStop();
        checkPlanAge(p);
        const go = [];
        for (const it of todo.slice(i, i + TRASH_BATCH)) {
          const why = await recheck(it);
          if (why) await book.save([logEntry(it, 'skipped', why)]); else go.push(it);
        }
        try {
          await trashItems(go, book);
        } catch (e) {
          if (!(e instanceof RpcRejected)) throw e;
          for (const g of e.sent) {
            if (!e.notDone && !(await stillPassing([g])).length) continue;
            try { await trashItems([g], book); }
            catch (e2) { if (!(e2 instanceof RpcRejected)) throw e2; await book.save([logEntry(g, 'failed', e2.message)]); }
          }
        }
        setStatus(`trash: ${Math.min(i + TRASH_BATCH, todo.length)}/${todo.length} (${tally()})`);
      }
    } finally {
      book.status.forEach((v, key) => (v === 'unknown' ? p.unsure.add(key) : p.unsure.delete(key)));
      p.pending = inTurn(p.pending.filter((x) => (book.status.get(x.mediaKey) || 'unknown') === 'unknown'), p);
      if (count('unknown')) log(`${count('unknown')} item(s) are unknown (they may or may not be in Trash). Look in Google Photos \u2192 Trash; "Download log" lists them.`);
    }
    log(`trash run finished: ${tally()}. Trash is recoverable for 60 days; nothing was emptied.`);
    await downloadTrashLog(s, p);
  }
  const logEntry = (it, status, reason) => ({ mediaKey: it.mediaKey, dedupKey: it.dedupKey, fileName: it.fileName, status, reason: reason || null, at: new Date().toISOString() });
  async function downloadTrashLog(s, p = plan) {
    const name = `trash-log-${fileTag(s.account)}.json`;
    const entries = await s.all('trashlog');
    download(name, { version: VERSION, account: s.account,
      planHash: p && p.account === s.account ? p.inventoryHash : null, entries });
    return { name, entries };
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
    const p = dlPlan;
    const t = readTokens();
    const s = await ensureAccount(t);
    if (t.account !== p.account) throw new Error('account changed since the plan was loaded');
    const mk = `dl:${p.createdMs}`;
    // finished items, not zip numbers: the zips change with the zip size
    const finished = new Set((await s.metaGet(mk))?.keys);
    const chunks = chunkPlan(p.downloads.filter((x) => !finished.has(x.mediaKey)), dlZipBytes());
    const pilot = parseInt(ui.dlFirstN.value, 10);
    const last = pilot > 0 ? Math.min(pilot, chunks.length) : chunks.length;
    const entries = [];
    log(`downloading ${last} of ${chunks.length} remaining zip(s); ${finished.size} item(s) already done. Download only creates a zip; nothing in Google changes.`);
    try {
      let started = false;
      for (let i = 0; i < last; i++) {
        checkStop();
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
        keys.forEach((k) => finished.add(k));
        await s.metaSet(mk, { keys: [...finished] });
        log(`zip ${i + 1}/${chunks.length}: ${keys.length} items, ${e.fileName || '?'} (${e.size != null ? (e.size / 1024 ** 3).toFixed(2) + ' GB' : 'size unknown'}); download triggered`);
      }
    } finally {
      if (entries.length) download(`download-log-${fileTag(p.account)}.json`, { version: VERSION, planCreatedMs: p.createdMs, account: p.account, chunks: entries });
    }
    log('download run finished. Check the browser download folder; import the zips with your own importer.');
  }

  // ---------- download ----------
  // Only the local part of the address goes into file names.
  const fileTag = (account) => String(account || '').split('@')[0].toLowerCase()
    .replace(/[^a-z0-9._-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '') || 'account';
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
  function showAccount() {
    if (!ui.account) return;
    let a = null;
    try { a = readTokens().account; } catch (e) { /* page data not ready */ }
    ui.account.textContent = a || 'account unknown';
  }

  async function run(fn) {
    if (busy) { log('already running'); return; }
    busy = true; stopRequested = false;
    ui.root.querySelectorAll('button[data-run]').forEach((b) => (b.disabled = true));
    try { pinned = readTokens().account; showAccount(); await fn(); setStatus('idle'); }
    catch (e) {
      if (e instanceof Stopped) { setStatus('stopped; progress is saved, press the button again to resume'); log('stopped'); }
      else if (e instanceof AuthError) { setStatus('PAUSED: reload this tab, then press the button again'); log(`session problem: ${e.message}. Reload the tab; progress is saved and resumes from the cursor.`); }
      else { setStatus('error'); log(`error: ${describe(e)}`); console.error(e); }
    } finally {
      pinned = undefined;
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
    ui.account = el('div', { style: 'color:#bbb;overflow-wrap:anywhere' });
    const body = el('div');
    const tog = el('button', { textContent: '_', style: 'cursor:pointer' });
    tog.onclick = () => { body.style.display = body.style.display === 'none' ? '' : 'none'; };
    head.append(tog);
    ui.year = input('year', 50); ui.from = input('from YYYY-MM-DD', 100); ui.to = input('to YYYY-MM-DD', 100);
    ui.planOwner = el('div', { style: 'color:#fc9;overflow-wrap:anywhere' });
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
        btn('Reset saved progress', () => run(doReset))),
      el('div', { style: 'margin-top:6px' }, 'Trash plan: ', ui.file),
      ui.planOwner,
      el('div', {}, ui.firstN, ui.confirm, btn('Start trash', () => run(doTrash)), btn('Download log', async () => {
        try { await downloadTrashLog(await storeFor(readTokens().account)); } catch (e) { log(`error: ${e.message}`); }
      }, false)),
      el('div', { style: 'margin-top:6px' }, 'Download plan: ', ui.dlFile),
      el('div', {}, 'zip GB ', ui.zipGB, ui.dlFirstN, btn('Start download', () => run(doDownloadPlan))),
      ui.status, ui.log);
    ui.root.append(head, ui.account, body);
    document.body.append(ui.root);
    showAccount();
    log('ready. Probe, Export and Export albums are read-only; Download only creates a zip; "Start trash" is the only action that changes Google (moves to Trash).');
  }

  buildUI();
})();
