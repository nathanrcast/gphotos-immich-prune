'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createHash, webcrypto } = require('node:crypto');
const { fakeIndexedDB } = require('./fakes/indexeddb');
const { fakeDom } = require('./fakes/dom');

const SCRIPT = fs.readFileSync(path.join(__dirname, '../../userscript/gphotos-immich-prune.user.js'), 'utf8');
const OLD = 'gphotos-immich-prune';
const ALICE = 'alice@example.com';
const BOB = 'bob@example.com';
const nameFor = (account) => `${OLD}:${createHash('sha256').update(account).digest('hex').slice(0, 16)}`;
const YEAR = 2015;
const TS = Date.UTC(YEAR, 5, 1);

// One library item per account, in the positions parseLibraryItem reads.
const libraryItem = (who) => [`${who}-key`, [null, 100, 100], TS, `${who}-dedup`, 0, null, null, [], {}];

// Page ids are indexes into `pages`.
const paged = (pages, id, make) => {
  const n = id || 0;
  return [pages[n].map(make), n + 1 < pages.length ? n + 1 : null];
};

// Loads the script into its own context. `tab` is what the Google Photos page exposes.
function load(indexedDB = fakeIndexedDB()) {
  const page = fakeDom();
  // items: what fDcn4b knows by mediaKey; reject: makes Google refuse a call
  // respond returns an HTTP status, 'lost' (no reply), 'garbled', 'no body', 'bad payload' or
  // 'empty payload'; reject returns true or an error code
  // albums, links, albumItems: pages of what Google lists; `ext` overrides an fDcn4b reply
  // raw: replaces a whole reply unless it returns undefined
  const tab = { albums: [[]], links: [[]], albumItems: {}, ext: {}, account: ALICE, sent: [], onSleep: null, respond: null, reject: null, confirm: true, asked: [], items: {}, signedOut: false, raw: null };
  let who; // answers belong to whoever signed the request
  let asked; // payload of the request being answered
  const answers = {
    lcxiM: () => [[libraryItem(who)], null, null],
    Z5xsfc: () => paged(tab.albums, asked[0], (a) => {
      const ext = [];
      ext[1] = a.title || a.key; ext[4] = !!a.shared;
      ext[3] = 'count' in a ? a.count : new Set((tab.albumItems[a.key] || [[]]).flat().map((i) => i.mediaKey)).size;
      return [a.key, { 72930366: ext }];
    }),
    F2A0H: () => paged(tab.links, asked[0], (key) => { const l = []; l[6] = key; return l; }),
    snAcKc: () => {
      const [first, next] = paged(tab.albumItems[asked[0]] || [[]], asked[1], (i) => [i.mediaKey, null, TS, i.dedupKey]);
      return [null, first, next];
    },
    EWgK9e: () => [[null, [[`${who}-key`, [null, null, null, `${who}.jpg`, null, null, null, null, null, 10]]]]],
    fDcn4b: () => {
      const item = tab.items[asked[0]];
      if (!item) return [[]];
      const x = [];
      x[0] = asked[0]; x[2] = item.fileName; x[11] = item.dedupKey; x[27] = [1];
      for (const [k, v] of Object.entries(tab.ext)) x[k] = v;
      return [x];
    },
    XwAOJf: () => [],
    yCLA7: () => ['token'],
    dnv2s: () => [[[[null, null, [['photos.zip', 'https://example.com/photos.zip', 1]]]]]],
  };
  // the script's waits cost no real time: each timer moves its clock forward
  let waited = 0;
  const context = {
    Date: class extends Date { static now() { return super.now() + waited; } },
    console: { log() {}, error() {} },
    document: page.document, URL: page.URL, Blob: page.Blob,
    indexedDB, crypto: webcrypto, TextEncoder, AbortSignal, atob,
    location: { pathname: '/' },
    unsafeWindow: {
      get WIZ_global_data() { return tab.signedOut ? undefined : { SNlM0e: `at:${tab.account}`, FdrFJe: 's', cfb2h: 'b', oPEP7c: tab.account }; },
    },
    confirm: (msg) => { tab.asked.push(msg); return typeof tab.confirm === 'function' ? tab.confirm(msg) : tab.confirm; },
    setTimeout: (fn, ms) => setImmediate(() => { waited += ms; if (tab.onSleep) tab.onSleep(); fn(); }),
    fetch: async (url, opts) => {
      const body = new URLSearchParams(opts.body);
      const [[[rpcid, payload]]] = JSON.parse(body.get('f.req'));
      tab.sent.push({ rpcid, at: body.get('at'), payload });
      asked = JSON.parse(payload);
      who = body.get('at').slice(3).split('@')[0];
      const reply = (tab.respond && tab.respond(rpcid)) || 200;
      if (reply === 'lost') throw new Error('connection reset');
      const status = typeof reply === 'string' ? 200 : reply;
      const refused = tab.reject && tab.reject(rpcid, asked);
      const answer = refused ? [null, null, null, [refused === true ? 3 : refused]]
        : reply === 'empty payload' ? [null, null, null, null]
          : [reply === 'bad payload' ? '[' : JSON.stringify(tab.raw?.(rpcid, asked) ?? answers[rpcid]()), null, null, null];
      const line = JSON.stringify([['wrb.fr', rpcid, ...answer]]);
      const text = async () => {
        if (reply === 'no body') throw new Error('stream interrupted');
        return reply === 'garbled' ? '<html>' : `)]}'\n\n${line}\n`;
      };
      return { status, ok: status === 200, text };
    },
  };
  const hooked = SCRIPT.replace(/\n}\)\(\);\s*$/, '\n  globalThis.__test = { run, api, storeFor };\n})();\n');
  assert.notStrictEqual(hooked, SCRIPT);
  vm.runInNewContext(hooked, context);

  const app = {
    indexedDB, page, tab, ...context.__test,
    advance: (ms) => { waited += ms; },
    log: () => page.textarea().value,
    press: async (label) => { await page.button(label).click(); },
    export: async () => { page.input('year').value = String(YEAR); await app.press('Export'); },
    pick: async (index, plan) => {
      const input = page.fileInputs()[index];
      input.files = [{ text: async () => JSON.stringify(plan) }];
      await input.onchange();
    },
    loadPlan: (plan) => app.pick(0, plan),
    loadDownloadPlan: (plan) => app.pick(1, plan),
  };
  return app;
}

const record = (id) => ({
  mediaKey: id, dedupKey: `${id}-dedup`, timestamp: TS, tzOffset: 0, width: 1, height: 1,
  fileName: `${id}.jpg`, infoDone: true, isOwned: true,
});
const logged = (id) => ({ mediaKey: id, dedupKey: `${id}-dedup`, fileName: `${id}.jpg`, status: 'trashed' });

// The database as v0.4 left it.
function seedOld(indexedDB, { account, records = [], trashlog = [], meta = [] }) {
  indexedDB.seed(OLD, 1, {
    records: { keyPath: 'mediaKey', rows: records },
    shared: { keyPath: 'k', rows: [] },
    meta: { keyPath: 'k', rows: account ? [{ k: 'account', v: account }, ...meta] : meta },
    trashlog: { keyPath: 'mediaKey', rows: trashlog },
  });
}

const aliceProgress = () => {
  const indexedDB = fakeIndexedDB();
  seedOld(indexedDB, {
    account: ALICE, records: [record('saved')], trashlog: [logged('gone')],
    meta: [{ k: `list:y${YEAR}`, v: { pageId: 'page-7', ts: TS, done: false, n: 1 } }],
  });
  return indexedDB;
};

const trashPlan = (account) => ({
  version: 1, kind: 'trash', account, createdMs: Date.now(), inventoryHash: 'h',
  immich: { userId: 'alice-id', userName: 'Alice' },
  items: [{ mediaKey: 'k1', dedupKey: 'd1', fileName: 'one.jpg' }],
});
const downloadPlan = (account) => ({
  version: 1, kind: 'download', account, createdMs: Date.now(), downloads: [{ mediaKey: 'k1', size: 1 }],
});

test('progress saved by v0.4 stays in use in the old database', async () => {
  const app = load(aliceProgress());
  await app.export();
  // its listing has no start time, so it begins at the top
  assert.strictEqual(JSON.parse(app.tab.sent.find((c) => c.rpcid === 'lcxiM').payload)[0], null);
  assert.deepStrictEqual(app.page.downloads[0].data.records.map((r) => r.mediaKey), ['alice-key', 'saved']);
  assert.deepStrictEqual(app.indexedDB.names(), [OLD]);
  assert.strictEqual(app.indexedDB.dump(OLD).version, 1);
});

test('the old database is used only for its recorded account', async () => {
  const app = load(aliceProgress());
  const before = app.indexedDB.dump(OLD);
  app.tab.account = BOB;
  await app.export();
  await app.press('Reset saved progress');
  assert.doesNotMatch(app.log(), /error:/);
  assert.deepStrictEqual(app.page.downloads[0].data.records.map((r) => r.mediaKey), ['bob-key']);
  assert.deepStrictEqual(app.indexedDB.dump(OLD), before);
  assert.deepStrictEqual(app.indexedDB.names(), [OLD, nameFor(BOB)]);
});

test('an old database with records but no account is left untouched', async () => {
  const indexedDB = fakeIndexedDB();
  seedOld(indexedDB, { records: [record('orphan')] });
  const before = indexedDB.dump(OLD);
  const app = load(indexedDB);
  await app.export();
  assert.match(app.log(), /no Google account recorded/);
  assert.deepStrictEqual(app.indexedDB.dump(OLD), before);
  assert.deepStrictEqual(app.page.downloads[0].data.records.map((r) => r.mediaKey), ['alice-key']);
  assert.deepStrictEqual(app.indexedDB.names(), [OLD, nameFor(ALICE)]);
});

test('a first run does not create the old database', async () => {
  const app = load();
  await app.export();
  assert.deepStrictEqual(app.indexedDB.names(), [nameFor(ALICE)]);
});

test('a changed account in the same page never reaches the previous database', async () => {
  const app = load();
  await app.export();
  const alice = app.indexedDB.dump(nameFor(ALICE));
  app.tab.account = BOB;
  await app.export();
  assert.deepStrictEqual(app.indexedDB.dump(nameFor(ALICE)), alice);
  assert.deepStrictEqual(app.indexedDB.dump(nameFor(BOB)).stores.records.map((r) => r.mediaKey), ['bob-key']);
});

test('reset is limited to the active account and downloads its trash log first', async () => {
  const indexedDB = aliceProgress();
  const app = load(indexedDB);
  await app.export();
  app.tab.account = BOB;
  await app.export();
  const bob = app.indexedDB.dump(nameFor(BOB));
  const alice = indexedDB.dump(OLD);
  indexedDB.seed(nameFor(BOB), 1, {
    records: { keyPath: 'mediaKey', rows: bob.stores.records },
    shared: { keyPath: 'k', rows: [] },
    meta: { keyPath: 'k', rows: bob.stores.meta },
    trashlog: { keyPath: 'mediaKey', rows: [logged('bob-gone')] },
  });
  const fresh = load(indexedDB);
  fresh.tab.account = BOB;
  await fresh.press('Reset saved progress');
  assert.deepStrictEqual(indexedDB.dump(OLD), alice);
  assert.deepStrictEqual(indexedDB.dump(nameFor(BOB)).stores, { records: [], shared: [], meta: [{ k: 'account', v: BOB }], trashlog: [] });
  assert.deepStrictEqual(fresh.page.downloads.map((d) => d.name), ['trash-log-bob.json']);
  assert.deepStrictEqual(fresh.page.downloads[0].data.entries, [logged('bob-gone')]);
});

test('reset after an account switch in one page spares the first account', async () => {
  const app = load(aliceProgress());
  await app.export();
  const alice = app.indexedDB.dump(OLD);
  app.tab.account = BOB;
  await app.export();
  await app.press('Reset saved progress');
  assert.deepStrictEqual(app.indexedDB.dump(OLD), alice);
  assert.deepStrictEqual(app.indexedDB.dump(nameFor(BOB)).stores.records, []);
});

test('a cancelled reset changes nothing', async () => {
  const app = load(aliceProgress());
  const before = app.indexedDB.dump(OLD);
  app.tab.confirm = false;
  await app.press('Reset saved progress');
  assert.strictEqual(app.tab.asked.length, 1);
  assert.deepStrictEqual(app.indexedDB.dump(OLD), before);
  assert.deepStrictEqual(app.page.downloads, []);
});

test('an account change between two calls stops the second', async () => {
  const app = load();
  await app.run(async () => {
    await app.api.links(null);
    app.tab.account = BOB;
    await app.api.links(null);
  });
  assert.strictEqual(app.tab.sent.length, 1);
  assert.match(app.log(), /account in this tab changed/);
});

test('an account change while waiting to send stops the call', async () => {
  const app = load();
  app.tab.onSleep = () => { app.tab.account = BOB; };
  await app.export();
  assert.deepStrictEqual(app.tab.sent, []);
  assert.match(app.log(), /account in this tab changed/);
});

test('tokens of another account from a re-read are never sent', async () => {
  const app = load();
  app.tab.respond = () => {
    app.tab.account = BOB;
    // the tab is back on the first account by the time of the next send
    app.tab.onSleep = () => { app.tab.account = ALICE; };
    return 401;
  };
  await app.export();
  assert.deepStrictEqual(app.tab.sent.map((c) => c.at), [`at:${ALICE}`]);
});

test('an account change mid-export keeps the progress with the first account', async () => {
  const app = load();
  app.tab.respond = () => { app.tab.account = BOB; };
  await app.export();
  assert.strictEqual(app.tab.sent.length, 1);
  assert.deepStrictEqual(app.indexedDB.names(), [nameFor(ALICE)]);
  assert.deepStrictEqual(app.indexedDB.dump(nameFor(ALICE)).stores.records.map((r) => r.mediaKey), ['alice-key']);
  assert.deepStrictEqual(app.page.downloads, []);
});

test('a trash plan for another account is not loaded', async () => {
  const app = load();
  await app.loadPlan(trashPlan(BOB));
  assert.match(app.log(), /plan refused: plan is for a different Google account/);
  assert.strictEqual(app.page.input('type count to confirm').disabled, true);
});

test('a loaded trash plan is not run under another account', async () => {
  const app = load();
  await app.loadPlan(trashPlan(ALICE));
  app.tab.account = BOB;
  app.page.input('type count to confirm').value = '1';
  await app.press('Start trash');
  assert.match(app.log(), /account changed since the plan was loaded/);
  assert.deepStrictEqual(app.tab.sent, []);
});

test('a download plan for another account is not loaded', async () => {
  const app = load();
  await app.loadDownloadPlan(downloadPlan(BOB));
  assert.match(app.log(), /download plan refused: plan is for a different Google account/);
});

test('a loaded download plan is not run under another account', async () => {
  const app = load();
  await app.loadDownloadPlan(downloadPlan(ALICE));
  app.tab.account = BOB;
  await app.press('Start download');
  assert.match(app.log(), /account changed since the plan was loaded/);
  assert.deepStrictEqual(app.tab.sent, []);
});

test('Download log holds only the active account entries', async () => {
  const app = load(aliceProgress());
  await app.loadPlan(trashPlan(ALICE));
  await app.press('Download log');
  app.tab.account = BOB;
  await app.press('Download log');
  const [alice, bob] = app.page.downloads;
  assert.deepStrictEqual([alice.name, alice.data.account, alice.data.planHash, alice.data.entries.length], ['trash-log-alice.json', ALICE, 'h', 1]);
  assert.deepStrictEqual([bob.name, bob.data.account, bob.data.planHash, bob.data.entries], ['trash-log-bob.json', BOB, null, []]);
});

test('downloads carry the local part of the address and the header shows the account', async () => {
  const app = load();
  assert.ok(app.page.texts().includes(ALICE));
  await app.export();
  await app.press('Export albums');
  assert.deepStrictEqual(app.page.downloads.map((d) => d.name), [`google-inventory-alice-${YEAR}.json`, 'google-albums-alice.json']);
  assert.doesNotMatch(app.log(), /@example/);
});

const item = (id) => ({ mediaKey: id, dedupKey: `${id}-dedup`, fileName: `${id}.jpg` });
const planOf = (ids, inventoryHash = 'h') => ({ ...trashPlan(ALICE), inventoryHash, items: ids.map(item) });

// Loads a plan of the given items, all of which pass the live re-check.
async function readyToTrash(ids) {
  const app = load();
  for (const id of ids) app.tab.items[id] = item(id);
  await app.loadPlan(planOf(ids, 'A'));
  app.page.input('type count to confirm').value = String(ids.length);
  return app;
}
const logOf = (app) => app.indexedDB.dump(nameFor(ALICE)).stores.trashlog.map((e) => [e.mediaKey, e.status]);
const isBatch = (rpcid, payload) => rpcid === 'XwAOJf' && payload[2].length > 1;

test('a rejected batch is retried item by item and logged', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  app.tab.reject = isBatch;
  await app.press('Start trash');
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed'], ['k2', 'trashed']]);
});

for (const [name, interrupt, message] of [
  ['Stop', (app) => app.page.button('Stop').click(), /stopped/],
  ['an account change', (app) => { app.tab.account = BOB; }, /account in this tab changed/],
]) {
  test(`${name} during the per-item fallback still logs what was trashed`, async () => {
    const app = await readyToTrash(['k1', 'k2', 'k3']);
    app.tab.reject = isBatch;
    app.tab.respond = (rpcid) => {
      // during the first single-item call
      if (rpcid === 'XwAOJf' && app.tab.sent.filter((c) => c.rpcid === 'XwAOJf').length === 2) interrupt(app);
    };
    await app.press('Start trash');
    assert.match(app.log(), message);
    assert.deepStrictEqual(logOf(app), [['k1', 'trashed']]);
    app.tab.account = ALICE;
    app.page.input('type count to confirm').value = '0';
    await app.press('Start trash');
    assert.match(app.log(), /type 2 in the confirm box/);
  });
}

test('a write that is aborted fails the job instead of hanging it', { timeout: 5000 }, async () => {
  const app = await readyToTrash(['k1']);
  app.indexedDB.failWrites.add('trashlog');
  await app.press('Start trash');
  assert.match(app.log(), /error: QuotaExceededError/);
});

const aliceReset = async (answers) => {
  const app = load(aliceProgress());
  const before = app.indexedDB.dump(OLD);
  app.tab.confirm = (msg) => answers.shift()(app, msg);
  await app.press('Reset saved progress');
  return { app, before };
};
const yes = () => true;

test('reset keeps everything unless the downloaded log is confirmed', async () => {
  const { app, before } = await aliceReset([yes, () => false]);
  assert.deepStrictEqual(app.indexedDB.dump(OLD), before);
  assert.deepStrictEqual(app.page.downloads.map((d) => d.name), ['trash-log-alice.json']);
  assert.match(app.tab.asked[1], /1 entries .*trash-log-alice\.json/);
});

test('reset is refused if the trash log grew after the download', async () => {
  const { app } = await aliceReset([yes, (a) => {
    a.indexedDB.add(OLD, 'trashlog', logged('later'));
    return true;
  }]);
  assert.match(app.log(), /trash log grew/);
  assert.strictEqual(app.indexedDB.dump(OLD).stores.trashlog.length, 2);
  assert.strictEqual(app.indexedDB.dump(OLD).stores.records.length, 1);
});

test('the old database keeps its owner after a reset', async () => {
  const { app } = await aliceReset([yes, yes]);
  assert.deepStrictEqual(app.indexedDB.dump(OLD).stores.records, []);
  const reloaded = load(app.indexedDB);
  await reloaded.export();
  assert.deepStrictEqual(reloaded.indexedDB.names(), [OLD]);
});

test('a database owned by another account is neither used nor reset', async () => {
  const indexedDB = fakeIndexedDB();
  indexedDB.seed(nameFor(ALICE), 1, {
    records: { keyPath: 'mediaKey', rows: [record('theirs')] },
    shared: { keyPath: 'k', rows: [] },
    meta: { keyPath: 'k', rows: [{ k: 'account', v: BOB }] },
    trashlog: { keyPath: 'mediaKey', rows: [] },
  });
  const before = indexedDB.dump(nameFor(ALICE));
  const app = load(indexedDB);
  await app.export();
  await app.press('Reset saved progress');
  assert.strictEqual(app.log().match(/belongs to another Google account/g).length, 2);
  assert.deepStrictEqual(app.tab.sent, []);
  assert.deepStrictEqual(app.tab.asked, []);
  assert.deepStrictEqual(indexedDB.dump(nameFor(ALICE)), before);
});

test('an old database that cannot be opened is not replaced by an empty one', async () => {
  const indexedDB = aliceProgress();
  indexedDB.failOpen.add(OLD);
  const app = load(indexedDB);
  await app.export();
  assert.match(app.log(), /error: UnknownError/);
  assert.deepStrictEqual(app.tab.sent, []);
  assert.deepStrictEqual(indexedDB.names(), [OLD]);
  indexedDB.failOpen.clear();
  await app.export();
  assert.strictEqual(app.page.downloads.length, 1);
});

test('without an account id nothing is opened or sent', async () => {
  const app = load();
  app.tab.account = null;
  await app.export();
  await app.press('Download log');
  assert.strictEqual(app.log().match(/cannot read the Google account id/g).length, 2);
  assert.deepStrictEqual(app.tab.sent, []);
  assert.deepStrictEqual(app.indexedDB.names(), []);
});

test('Download log without session tokens shows the error', async () => {
  const app = load();
  app.tab.signedOut = true;
  await app.press('Download log');
  assert.match(app.log(), /error: WIZ_global_data not available/);
});

test('a second job does not start while one is running', async () => {
  const app = load();
  let release;
  let second = false;
  const first = app.run(async () => {
    await new Promise((resolve) => { release = resolve; });
    await app.api.links(null);
  });
  await app.run(async () => { second = true; });
  assert.strictEqual(second, false);
  assert.match(app.log(), /already running/);
  release();
  await first;
  assert.strictEqual(app.tab.sent.length, 1);
});

test('reset is not possible while a job runs', async () => {
  const app = load(aliceProgress());
  let release;
  const job = app.run(() => new Promise((resolve) => { release = resolve; }));
  const reset = app.page.button('Reset saved progress');
  assert.strictEqual(reset.disabled, true);
  await reset.onclick();
  assert.deepStrictEqual(app.tab.asked, []);
  release();
  await job;
  assert.strictEqual(reset.disabled, false);
});

test('a trash plan picked during a run does not replace the running one', async () => {
  const app = await readyToTrash(['k1']);
  let picked;
  app.tab.respond = (rpcid) => { if (rpcid === 'fDcn4b') picked = app.loadPlan(planOf(['k8', 'k9'], 'B')); };
  await app.press('Start trash');
  await picked;
  assert.strictEqual(app.page.downloads[0].data.planHash, 'A');
  app.page.input('type count to confirm').value = '0';
  await app.press('Start trash');
  assert.match(app.log(), /type 2 in the confirm box/);
});

test('a download plan picked during a run does not replace the running one', async () => {
  const app = load();
  const first = downloadPlan(ALICE);
  await app.loadDownloadPlan(first);
  let picked;
  app.tab.respond = (rpcid) => { if (rpcid === 'yCLA7') picked = app.loadDownloadPlan({ ...first, createdMs: first.createdMs - 1000 }); };
  await app.press('Start download');
  await picked;
  assert.strictEqual(app.page.downloads[0].data.planCreatedMs, first.createdMs);
});

test('file names are sanitised', async () => {
  const app = load();
  for (const local of ['a.b+tag', 'Alic\u00e9', '\u4f8b\u3048', '']) {
    app.tab.account = `${local}@example.com`;
    await app.press('Download log');
  }
  assert.deepStrictEqual(app.page.downloads.map((d) => d.name),
    ['a.b-tag', 'alic', 'account', 'account'].map((n) => `trash-log-${n}.json`));
});

// ---------- trash log completeness ----------

const sends = (app) => app.tab.sent.filter((c) => c.rpcid === 'XwAOJf');
const calls = (app) => app.tab.sent.map((c) => c.rpcid);
const entry = (app, id) => app.indexedDB.dump(nameFor(ALICE)).stores.trashlog.find((e) => e.mediaKey === id);
const trash = async (app, n) => {
  app.page.input('type count to confirm').value = String(n);
  await app.press('Start trash');
};
// A second tab on the same database, with the same plan loaded and every item still passing.
async function twoTabs(ids) {
  const a = await readyToTrash(ids);
  const b = load(a.indexedDB);
  for (const id of ids) b.tab.items[id] = item(id);
  await b.loadPlan(planOf(ids, 'A'));
  b.page.input('type count to confirm').value = String(ids.length);
  return [a, b];
}
// Another tab logs `ids` as trashed at this tab's first `at` call, so after the batch has read the log.
const otherTabTrashes = (app, ids, at, then = () => {}) => {
  let done = false;
  app.tab.respond = (rpcid) => {
    if (rpcid === at && !done) {
      done = true;
      for (const id of ids) app.indexedDB.add(nameFor(ALICE), 'trashlog', logged(id));
    }
    return then(rpcid);
  };
};
// A reply lost on every send; `then` runs at each one.
const loseTrashReplies = (app, then = () => {}) => {
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf') { then(); return 'lost'; } };
};

test('the items are logged as unknown before the trash call goes out', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  let during;
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf') during = logOf(app); };
  await app.press('Start trash');
  assert.deepStrictEqual(during, [['k1', 'unknown'], ['k2', 'unknown']]);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed'], ['k2', 'trashed']]);
});

for (let attempt = 1; attempt <= 6; attempt++) {
  test(`a reply lost at attempt ${attempt}, then Stop, leaves every item sent in the log`, async () => {
    const app = await readyToTrash(['k1', 'k2']);
    loseTrashReplies(app, () => { if (sends(app).length === attempt) app.page.button('Stop').click(); });
    await app.press('Start trash');
    assert.strictEqual(sends(app).length, attempt);
    assert.deepStrictEqual(logOf(app), [['k1', 'unknown'], ['k2', 'unknown']]);
    assert.match(entry(app, 'k1').reason, /no clear reply: network: connection reset/);
  });
}

for (const [name, reply] of [['a lost reply', 'lost'], ['HTTP 500', 500], ['HTTP 408', 408], ['an unreadable reply', 'garbled'],
  ['a body that cannot be read', 'no body'], ['a payload that cannot be parsed', 'bad payload'], ['an empty payload', 'empty payload']]) {
  test(`after ${name} the items are logged unknown and re-checked before the second send`, async () => {
    const app = await readyToTrash(['k1', 'k2']);
    let during;
    app.tab.respond = (rpcid) => {
      if (rpcid === 'fDcn4b' && sends(app).length === 1) during = during || entry(app, 'k1');
      if (rpcid === 'XwAOJf' && sends(app).length === 1) return reply;
    };
    await app.press('Start trash');
    assert.deepStrictEqual(calls(app), ['fDcn4b', 'fDcn4b', 'XwAOJf', 'fDcn4b', 'fDcn4b', 'XwAOJf']);
    assert.match(during.reason, /no clear reply/);
    assert.deepStrictEqual(logOf(app), [['k1', 'trashed'], ['k2', 'trashed']]);
  });
}

test('HTTP 429 is sent again without a re-check', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf' && sends(app).length === 1) return 429; };
  await app.press('Start trash');
  assert.deepStrictEqual(calls(app), ['fDcn4b', 'XwAOJf', 'XwAOJf']);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed']]);
});

test('reads still retry a lost reply themselves', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.respond = (rpcid) => { if (rpcid === 'fDcn4b' && app.tab.sent.length === 1) return 'lost'; };
  await app.press('Start trash');
  assert.deepStrictEqual(calls(app), ['fDcn4b', 'fDcn4b', 'XwAOJf']);
});

test('an item that fails the re-check after a lost reply stays unknown and is not sent again', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  app.tab.respond = (rpcid) => {
    if (rpcid !== 'XwAOJf' || sends(app).length !== 1) return undefined;
    delete app.tab.items.k1; // Google did move it; the live site's answer for it is not known
    return 'lost';
  };
  await app.press('Start trash');
  assert.deepStrictEqual(sends(app).map((c) => JSON.parse(c.payload)[2]), [['k1-dedup', 'k2-dedup'], ['k2-dedup']]);
  assert.deepStrictEqual(logOf(app), [['k1', 'unknown'], ['k2', 'trashed']]);
  assert.match(app.log(), /trashed 1, skipped 0, failed 0, unknown 1/);
  await trash(app, 1);
  assert.strictEqual(sends(app).length, 2);
  assert.deepStrictEqual(logOf(app), [['k1', 'unknown'], ['k2', 'trashed']]);
});

test('six lost replies end the run with the items unknown', async () => {
  const app = await readyToTrash(['k1']);
  loseTrashReplies(app);
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 6);
  assert.match(app.log(), /error: XwAOJf failed after 6 attempts/);
  assert.deepStrictEqual(logOf(app), [['k1', 'unknown']]);
});

test('unknown items come back as pending, are named, and are trashed once they pass the re-check', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  loseTrashReplies(app, () => app.page.button('Stop').click());
  await app.press('Start trash');
  const later = load(app.indexedDB);
  await later.loadPlan(planOf(['k1', 'k2'], 'A'));
  assert.match(later.log(), /2 not yet processed/);
  assert.match(later.log(), /2 item\(s\) are unknown[^\n]*\n[^\n]* k1\.jpg\n[^\n]* k2\.jpg/);
  later.tab.items.k1 = item('k1'); // k1 was restored or never moved; k2 does not pass
  await trash(later, 2);
  assert.deepStrictEqual(logOf(later), [['k1', 'trashed'], ['k2', 'unknown']]);
  assert.deepStrictEqual(sends(later).map((c) => JSON.parse(c.payload)[2]), [['k1-dedup']]);
});

test('a rejection after a lost reply does not turn unknown into failed', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf' && sends(app).length === 1) return 'lost'; };
  app.tab.reject = (rpcid) => rpcid === 'XwAOJf';
  await app.press('Start trash');
  assert.deepStrictEqual(logOf(app), [['k1', 'unknown']]);
});

test('after a lost reply, a rejected batch is retried only for the items that passed again', async () => {
  const app = await readyToTrash(['k1', 'k2', 'k3']);
  app.tab.respond = (rpcid) => {
    if (rpcid !== 'XwAOJf' || sends(app).length !== 1) return undefined;
    delete app.tab.items.k1;
    return 'lost';
  };
  app.tab.reject = isBatch;
  await app.press('Start trash');
  assert.deepStrictEqual(sends(app).map((c) => JSON.parse(c.payload)[2].join()),
    ['k1-dedup,k2-dedup,k3-dedup', 'k2-dedup,k3-dedup', 'k2-dedup', 'k3-dedup']);
  assert.deepStrictEqual(logOf(app), [['k1', 'unknown'], ['k2', 'unknown'], ['k3', 'unknown']].map(([k, v]) => [k, k === 'k1' ? v : 'trashed']));
});

test('a call that was clearly not made leaves no unknown entry', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.respond = (rpcid) => (rpcid === 'XwAOJf' ? 401 : undefined);
  await app.press('Start trash');
  assert.match(app.log(), /session problem/);
  assert.deepStrictEqual(logOf(app), []);
});

test('two tabs with the same plan lose no trashed entry', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  app.tab.items = {};
  otherTabTrashes(app, ['k1', 'k2'], 'fDcn4b');
  await app.press('Start trash');
  assert.match(app.log(), /trashed 2, skipped 0/);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed'], ['k2', 'trashed']]);
});

test('trashed is final when two tabs write at the same moment', async () => {
  const indexedDB = fakeIndexedDB();
  const [a, b] = await Promise.all([load(indexedDB).storeFor(ALICE), load(indexedDB).storeFor(ALICE)]);
  for (const [i, status] of ['skipped', 'failed', 'unknown'].entries()) {
    const id = `k${i}`;
    await Promise.all([a.logSave([{ ...logged(id), status: 'trashed' }]), b.logSave([{ ...logged(id), status }])]);
    assert.strictEqual(indexedDB.dump(nameFor(ALICE)).stores.trashlog[i].status, 'trashed', status);
  }
});

const unsaved = (app) => app.page.downloads.filter((d) => d.name === 'trash-log-unsaved-alice.json');

test('a log write that fails after the trash call stops the run and downloads the entries', async () => {
  const ids = Array.from({ length: 26 }, (_, i) => `k${String(i).padStart(2, '0')}`);
  const app = await readyToTrash(ids);
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf') app.indexedDB.failWrites.add('trashlog'); };
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 1);
  assert.strictEqual(calls(app).filter((c) => c === 'fDcn4b').length, 25);
  assert.match(app.log(), /could not save the trash log: QuotaExceededError/);
  assert.match(app.log(), /25 items were trashed but not logged/);
  assert.match(app.log(), /error: QuotaExceededError/);
  const [file] = unsaved(app);
  assert.deepStrictEqual(file.data.entries.map((e) => [e.mediaKey, e.status]), ids.slice(0, 25).map((id) => [id, 'trashed']));
  assert.deepStrictEqual([file.data.account, file.data.planHash], [ALICE, 'A']);
});

test('nothing is sent when the log cannot be written', async () => {
  const app = await readyToTrash(['k1']);
  app.indexedDB.failWrites.add('trashlog');
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 0);
  assert.match(app.log(), /nothing more was sent/);
});

test('a failed write of an unknown entry still downloads it', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf') { app.indexedDB.failWrites.add('trashlog'); return 'lost'; } };
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 1);
  assert.deepStrictEqual(unsaved(app)[0].data.entries.map((e) => e.status), ['unknown']);
});

test('reset keeps everything if an entry changed after the download', async () => {
  const skipped = { ...logged('gone'), status: 'skipped' };
  const indexedDB = aliceProgress();
  indexedDB.add(OLD, 'trashlog', skipped);
  const app = load(indexedDB);
  app.tab.confirm = (msg) => { if (/Check that/.test(msg)) indexedDB.add(OLD, 'trashlog', logged('gone')); return true; };
  await app.press('Reset saved progress');
  assert.match(app.log(), /trash log grew/);
  assert.deepStrictEqual(indexedDB.dump(OLD).stores.trashlog, [logged('gone')]);
});

test('an entry another tab writes while reset runs is not lost', async () => {
  const indexedDB = aliceProgress();
  const other = await load(indexedDB).storeFor(ALICE);
  const app = load(indexedDB);
  let write;
  app.tab.confirm = (msg) => {
    // starts once the reset is past its last prompt
    if (/Check that/.test(msg)) setImmediate(() => { write = other.logSave([logged('later')]); });
    return true;
  };
  await app.press('Reset saved progress');
  await write;
  assert.ok(indexedDB.dump(OLD).stores.trashlog.some((e) => e.mediaKey === 'later') || /trash log grew/.test(app.log()));
});

test('a reset that cannot be written keeps everything, owner included', async () => {
  const indexedDB = aliceProgress();
  const before = indexedDB.dump(OLD);
  indexedDB.failWrites.add('trashlog');
  const app = load(indexedDB);
  await app.press('Reset saved progress');
  assert.match(app.log(), /error: QuotaExceededError/);
  assert.deepStrictEqual(indexedDB.dump(OLD), before);
});

test('v0.4 and v0.5 log entries load unchanged and count as done for an earlier plan', async () => {
  const written = new Date(Date.now() - 3600 * 1000).toISOString();
  const entries = ['trashed', 'skipped', 'failed'].map((status, i) => ({ ...logged(`k${i}`), status, reason: null, at: written }));
  const indexedDB = fakeIndexedDB();
  seedOld(indexedDB, { account: ALICE, trashlog: entries });
  const app = load(indexedDB);
  await app.loadPlan({ ...planOf(['k0', 'k1', 'k2']), createdMs: Date.parse(entries[0].at) - 1 });
  assert.match(app.log(), /3 items \(0 not yet processed\)/);
  await app.press('Download log');
  assert.deepStrictEqual(app.page.downloads[0].data.entries, entries);
  assert.strictEqual(indexedDB.dump(OLD).version, 1);
});

test('a second tab sending again never downgrades a trashed entry, even in flight', async () => {
  const app = await readyToTrash(['k1']);
  let during;
  otherTabTrashes(app, ['k1'], 'fDcn4b', (rpcid) => { if (rpcid === 'XwAOJf') during = logOf(app); });
  await app.press('Start trash');
  assert.deepStrictEqual(during, [['k1', 'trashed']]);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed']]);
});

test('what another tab trashed after the plan was loaded is not sent again', async () => {
  const [a, b] = await twoTabs(['k1', 'k2']);
  a.page.input('first N only (pilot)').value = '1';
  await trash(a, 1);
  await b.press('Start trash');
  assert.deepStrictEqual(sentKeys(b), [['k2-dedup']]);
  assert.deepStrictEqual(calls(b), ['fDcn4b', 'XwAOJf']);
  assert.match(b.log(), /1 item\(s\) not sent: the trash log already has them as trashed/);
  assert.match(b.log(), /trash run finished: trashed 1, skipped 0, failed 0, unknown 0/);
  await trash(b, 0);
  assert.strictEqual(sends(b).length, 1);
  assert.match(b.log(), /trashing 0 item\(s\)/);
});

test('the trash log is read again for every batch', async () => {
  const app = await readyToTrash(thirty);
  otherTabTrashes(app, thirty.slice(25, 29), 'XwAOJf');
  await app.press('Start trash');
  assert.deepStrictEqual(sentKeys(app)[1], [`${thirty[29]}-dedup`]);
  assert.match(app.log(), /4 item\(s\) not sent/);
});

test('a trash log that cannot be read stops the run before the next send', async () => {
  const app = await readyToTrash(thirty);
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf') app.indexedDB.faults.failReads.add('trashlog'); };
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 1);
  assert.strictEqual(calls(app).length, 26);
  assert.match(app.log(), /error: UnknownError/);
  app.tab.respond = null;
  app.indexedDB.faults.failReads.clear();
  await trash(app, 5);
  assert.deepStrictEqual(sentKeys(app)[1], thirty.slice(25).map((id) => `${id}-dedup`));
});

test('an item another tab left unknown is still re-checked and sent', async () => {
  const app = await readyToTrash(['k1']);
  app.indexedDB.add(nameFor(ALICE), 'trashlog', { ...logged('k1'), status: 'unknown' });
  await app.press('Start trash');
  assert.deepStrictEqual(calls(app), ['fDcn4b', 'XwAOJf']);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed']]);
});

test('taking back an unsent mark leaves what another tab logged meanwhile', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.respond = (rpcid) => {
    if (rpcid !== 'XwAOJf') return undefined;
    app.indexedDB.add(nameFor(ALICE), 'trashlog', logged('k1'));
    return 401;
  };
  await app.press('Start trash');
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed']]);
});

test('taking back an unsent mark restores the earlier unknown entry', async () => {
  const app = await readyToTrash(['k1']);
  loseTrashReplies(app, () => app.page.button('Stop').click());
  await app.press('Start trash');
  const before = entry(app, 'k1');
  app.tab.respond = (rpcid) => (rpcid === 'XwAOJf' ? 401 : undefined);
  await trash(app, 1);
  assert.deepStrictEqual(entry(app, 'k1'), before);
});

test('a failed write request still reports and downloads the unsaved entries', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf') app.indexedDB.faults.failRequests.add('trashlog'); };
  await app.press('Start trash');
  assert.match(app.log(), /could not save the trash log: QuotaExceededError/);
  assert.match(app.log(), /1 items were trashed but not logged/);
  assert.match(app.log(), /error: QuotaExceededError/);
  assert.deepStrictEqual(unsaved(app)[0].data.entries.map((e) => e.status), ['trashed']);
});

const pilot = async (app, n) => {
  app.page.input('first N only (pilot)').value = String(n);
  await trash(app, n);
};
const thirty = Array.from({ length: 30 }, (_, i) => `k${String(i).padStart(2, '0')}`);
const sentKeys = (app) => sends(app).map((c) => JSON.parse(c.payload)[2]);
// The first batch of 25 loses its reply and then no longer passes the re-check.
async function stuckBatch() {
  const app = await readyToTrash(thirty);
  app.tab.respond = (rpcid) => {
    if (rpcid !== 'XwAOJf' || sends(app).length !== 1) return undefined;
    for (const id of thirty.slice(0, 25)) delete app.tab.items[id];
    return 'lost';
  };
  await pilot(app, 25);
  assert.match(app.log(), /trashed 0, skipped 0, failed 0, unknown 25/);
  return app;
}

test('unknown items do not block the next pilot in the same tab', async () => {
  const app = await stuckBatch();
  await pilot(app, 10);
  assert.deepStrictEqual(sentKeys(app)[1], thirty.slice(25).map((id) => `${id}-dedup`));
});

test('unknown items go last when the plan is loaded again', async () => {
  const app = await stuckBatch();
  const later = load(app.indexedDB);
  for (const id of thirty.slice(25)) later.tab.items[id] = item(id);
  await later.loadPlan(planOf(thirty, 'A'));
  await pilot(later, 10);
  assert.deepStrictEqual(sentKeys(later), [thirty.slice(25).map((id) => `${id}-dedup`)]);
});

test('an unknown item is retried from the same tab', async () => {
  const app = await readyToTrash(['k1']);
  loseTrashReplies(app, () => app.page.button('Stop').click());
  await app.press('Start trash');
  app.tab.respond = null;
  await trash(app, 1);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed']]);
});

test('an account change while the log is written stops the send', async () => {
  const app = await readyToTrash(['k1']);
  app.indexedDB.faults.onWrite = (store) => { if (store === 'trashlog') app.tab.account = BOB; };
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 0);
  assert.match(app.log(), /account in this tab changed/);
  assert.deepStrictEqual(logOf(app), []);
});

for (const code of [3, 5, 7, 9, 16]) {
  test(`code ${code} says not done: a rejected single item is logged failed`, async () => {
    const app = await readyToTrash(['k1']);
    app.tab.reject = (rpcid) => rpcid === 'XwAOJf' && code;
    await app.press('Start trash');
    assert.deepStrictEqual(logOf(app), [['k1', 'failed']]);
  });
}

test('a clear rejection of a batch is retried item by item without a re-check, and logged failed', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  app.tab.reject = (rpcid, payload) => rpcid === 'XwAOJf' && (isBatch(rpcid, payload) || payload[2][0] === 'k2-dedup') && 9;
  await app.press('Start trash');
  assert.deepStrictEqual(calls(app), ['fDcn4b', 'fDcn4b', 'XwAOJf', 'XwAOJf', 'XwAOJf']);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed'], ['k2', 'failed']]);
});

for (const code of [4, 13, 14]) {
  test(`an unclear code ${code} for a single item leaves it unknown`, async () => {
    const app = await readyToTrash(['k1']);
    app.tab.reject = (rpcid) => rpcid === 'XwAOJf' && code;
    await app.press('Start trash');
    assert.deepStrictEqual(logOf(app), [['k1', 'unknown']]);
    assert.ok(entry(app, 'k1').reason.includes(`no clear answer: XwAOJf rejected (${code})`));
  });
}

test('an unclear code for a batch re-checks each item before its single send', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  app.tab.reject = (rpcid, payload) => {
    if (!isBatch(rpcid, payload)) return false;
    delete app.tab.items.k1;
    return 13;
  };
  await app.press('Start trash');
  assert.deepStrictEqual(calls(app), ['fDcn4b', 'fDcn4b', 'XwAOJf', 'fDcn4b', 'fDcn4b', 'XwAOJf']);
  assert.deepStrictEqual(sentKeys(app)[1], ['k2-dedup']);
  assert.deepStrictEqual(logOf(app), [['k1', 'unknown'], ['k2', 'trashed']]);
});

test('an unclear code followed by a clear one stays unknown', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  app.tab.reject = (rpcid, payload) => rpcid === 'XwAOJf' && (isBatch(rpcid, payload) ? 13 : 3);
  await app.press('Start trash');
  assert.deepStrictEqual(logOf(app), [['k1', 'unknown'], ['k2', 'unknown']]);
});

// ---------- plans and their Immich owner ----------

const loadWith = async (change) => {
  const app = load();
  const p = planOf(['k1']);
  change(p);
  await app.loadPlan(p);
  return app;
};
const refused = (app, why) => {
  assert.match(app.log(), why);
  assert.strictEqual(app.page.input('type count to confirm').disabled, true);
  assert.doesNotMatch(app.log(), /plan loaded/);
};

for (const [name, immich] of [['no immich field', undefined], ['no user id', { userName: 'Alice' }],
  ['an empty user id', { userId: '', userName: 'Alice' }], ['a user id that is not text', { userId: true }]]) {
  test(`a trash plan with ${name} is refused`, async () => {
    const app = await loadWith((p) => { p.immich = immich; });
    refused(app, /plan refused: plan has no Immich owner.*Update the CLI and run `match` again/);
    app.page.input('type count to confirm').value = '1';
    await app.press('Start trash');
    assert.match(app.log(), /load a plan first/);
    assert.deepStrictEqual(app.tab.sent, []);
  });
}

test('a refused plan clears the one loaded before, and its owner line', async () => {
  const app = await loadWith(() => {});
  await app.loadPlan({ ...planOf(['k1']), immich: undefined });
  assert.ok(!app.page.texts().some((t) => /Immich account of this plan/.test(t)));
  await app.press('Start trash');
  assert.match(app.log(), /load a plan first/);
});

test('the trash call moves to Trash, with exactly the checked items', async () => {
  const app = await readyToTrash(['k1', 'k2']);
  await app.press('Start trash');
  assert.deepStrictEqual(sends(app).map((c) => JSON.parse(c.payload)), [[null, 1, ['k1-dedup', 'k2-dedup'], 3]]);
});

test('a count typed for one plan does not confirm the next', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.items.k2 = item('k2');
  await app.loadPlan(planOf(['k2'], 'B'));
  await app.press('Start trash');
  assert.match(app.log(), /type 1 in the confirm box/);
  assert.deepStrictEqual(app.tab.sent, []);
});

test('the Immich account of the plan is shown on load and at the confirmation', async () => {
  const app = await loadWith(() => {});
  const line = "Immich account of this plan: Alice. 0 item(s) rest on another person's copy.";
  assert.ok(app.page.texts().includes(line));
  assert.ok(app.log().includes(line));
  assert.match(app.log(), /Check that Alice is the right Immich account/);
  await app.press('Start trash');
  assert.match(app.log(), /type 1 in the confirm box to proceed \(Immich account of this plan: Alice\)/);
});

test('a plan without a user name shows the user id', async () => {
  const app = await loadWith((p) => { p.immich = { userId: 'alice-id', userName: null }; });
  assert.match(app.log(), /Immich account of this plan: user alice-id\./);
});

test('items resting on another copy are counted per owner, as text', async () => {
  const app = load();
  const p = planOf(['k1', 'k2', 'k3', 'k4']);
  p.immich.userName = '<b>Alice</b>';
  Object.assign(p.items[0], { owner: '' });
  Object.assign(p.items[1], { owner: '<img src=x>' });
  Object.assign(p.items[2], { owner: '<img src=x>' });
  Object.assign(p.items[3], { owner: 'Bob' });
  await app.loadPlan(p);
  assert.ok(app.page.texts().includes("Immich account of this plan: <b>Alice</b>. 3 item(s) rest on another person's copy (<img src=x>: 2, Bob: 1)."));
  assert.doesNotMatch(SCRIPT, /innerHTML|insertAdjacentHTML|outerHTML/);
});

test('a plan older than 7 days is refused, a younger one loads', async () => {
  const week = 7 * 24 * 3600 * 1000;
  refused(await loadWith((p) => { p.createdMs -= week + 60000; }), /plan refused: plan is older than 7 days/);
  assert.match((await loadWith((p) => { p.createdMs -= week - 60000; })).log(), /plan loaded/);
});

test('only a trash plan loads as one', async () => {
  for (const kind of ['download', 'albums', '']) {
    refused(await loadWith((p) => { p.kind = kind; }), /plan refused: not a valid plan\.json/);
  }
});

test('a download plan needs no Immich owner', async () => {
  const app = load();
  await app.loadDownloadPlan(downloadPlan(ALICE));
  assert.match(app.log(), /download plan loaded/);
});

// ---------- the live re-check ----------

// The fDcn4b reply positions: file name 2, albums 19, dedupKey 11, source 27.
const albumRef = (shared) => { const ext = []; ext[4] = shared; return ['album', { 72930366: ext }]; };
for (const [name, ext, reason] of [
  ['in a shared album', { 19: [albumRef(false), albumRef(true)] }, 'in shared album'],
  ['added by someone else to a shared album', { 27: [3] }, 'not owned'],
  ['shared by a partner', { 27: [4] }, 'not owned'],
  ['of unknown owner', { 27: undefined }, 'owner unknown'],
  ['renamed', { 2: 'other.jpg' }, 'filename changed'],
  ['with another dedupKey', { 11: 'other' }, 'dedupKey changed'],
]) {
  test(`an item ${name} is skipped by the re-check`, async () => {
    const app = await readyToTrash(['k1']);
    app.tab.ext = ext;
    await app.press('Start trash');
    assert.strictEqual(sends(app).length, 0);
    assert.strictEqual(entry(app, 'k1').reason, reason);
    assert.strictEqual(entry(app, 'k1').status, 'skipped');
  });
}

test('an item only in an album that is not shared passes the re-check', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.ext = { 19: [albumRef(false)] };
  await app.press('Start trash');
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed']]);
});

for (const [name, field, reason] of [['dedupKey', 'dedupKey', 'dedupKey changed'], ['file name', 'fileName', 'filename changed']]) {
  test(`an item with no ${name} in the plan or in the reply is skipped`, async () => {
    const app = load();
    const p = planOf(['k1']);
    p.items[0][field] = null; // Google's reply carries null for a missing value
    app.tab.items.k1 = p.items[0];
    await app.loadPlan(p);
    await trash(app, 1);
    assert.strictEqual(sends(app).length, 0);
    assert.strictEqual(entry(app, 'k1').reason, reason);
  });
}

test('an item whose re-check is rejected is skipped', async () => {
  const app = await readyToTrash(['k1']);
  app.tab.reject = (rpcid) => rpcid === 'fDcn4b';
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 0);
  assert.strictEqual(entry(app, 'k1').reason, 'recheck rejected');
});

// ---------- the shared-album index ----------

// Exports Alice's one library item and returns its inSharedAlbum.
const exported = async (setup) => {
  const app = load();
  setup(app.tab);
  await app.export();
  return app.page.downloads[0].data.records[0].inSharedAlbum;
};
const same = { mediaKey: 'alice-key', dedupKey: 'x' };
const copy = { mediaKey: 'x', dedupKey: 'alice-dedup' };
const other = { mediaKey: 'x', dedupKey: 'y' };
const sharedAlbum = (items) => (tab) => { tab.albums = [[{ key: 'a1', shared: true }]]; tab.albumItems.a1 = [items]; };

test('an item in no shared album is exported as not shared', async () => {
  assert.strictEqual(await exported(sharedAlbum([other])), false);
  assert.strictEqual(await exported((tab) => { sharedAlbum([same])(tab); tab.albums[0][0].shared = false; }), false);
});

test('a shared album item is flagged by mediaKey', async () => {
  assert.strictEqual(await exported(sharedAlbum([same])), true);
});

test('a shared album item is flagged by dedupKey', async () => {
  assert.strictEqual(await exported(sharedAlbum([copy])), true);
});

test('every page of albums and of album items is read', async () => {
  assert.strictEqual(await exported((tab) => {
    tab.albums = [[{ key: 'a0' }], [{ key: 'a1', shared: true }]];
    tab.albumItems.a1 = [[other], [copy]];
  }), true);
});

test('items behind a shared link are flagged, on every page of links', async () => {
  assert.strictEqual(await exported((tab) => { tab.links = [['l0'], ['l1']]; tab.albumItems.l1 = [[copy]]; }), true);
});

test('a shared link to a single item flags that item', async () => {
  const flagged = await exported((tab) => {
    tab.links = [['alice-key']];
    tab.reject = (rpcid) => rpcid === 'snAcKc';
  });
  assert.strictEqual(flagged, true);
});

for (const [name, setup] of [
  ['a shared album', sharedAlbum([other])],
  ['a linked album', (tab) => { tab.albums = [[{ key: 'a1' }]]; tab.links = [['a1']]; }],
]) {
  test(`membership is unknown when ${name} cannot be read`, async () => {
    assert.strictEqual(await exported((tab) => { setup(tab); tab.reject = (rpcid) => rpcid === 'snAcKc'; }), null);
  });
}

test('a shared-album index older than an hour is built again', async () => {
  const app = load();
  await app.export();
  const st = app.indexedDB.dump(nameFor(ALICE)).stores.meta.find((m) => m.k === 'shared');
  app.indexedDB.add(nameFor(ALICE), 'meta', { k: 'shared', v: { ...st.v, finishedAt: st.v.finishedAt - 3600 * 1000 - 60000 } });
  sharedAlbum([same])(app.tab);
  await app.export();
  assert.strictEqual(app.page.downloads[1].data.records[0].inSharedAlbum, true);
});

test('Export albums leaves out shared and linked albums', async () => {
  const app = load();
  app.tab.albums = [[{ key: 'own' }, { key: 'shared', shared: true }, { key: 'linked' }]];
  app.tab.links = [['linked']];
  await app.press('Export albums');
  assert.deepStrictEqual(app.page.downloads[0].data.albums.map((a) => a.mediaKey), ['own']);
  assert.deepStrictEqual(app.tab.sent.filter((c) => c.rpcid === 'snAcKc').map((c) => JSON.parse(c.payload)[0]), ['own']);
});

// ---------- stale state ----------

const DAY = 24 * 3600 * 1000;
const flag = (app, n = 0) => app.page.downloads[n].data.records[0].inSharedAlbum;
const meta = (app, k) => app.indexedDB.dump(nameFor(ALICE)).stores.meta.find((m) => m.k === k)?.v;
const counted = (count, pages) => (tab) => { tab.albums = [[{ key: 'a1', shared: true, count }]]; tab.albumItems.a1 = pages; };

test('membership is unknown when fewer shared items are read than the album holds', async () => {
  assert.strictEqual(await exported(counted(2, [[other]])), null);
  assert.strictEqual(await exported(counted(2, [[other], [{ mediaKey: 'z', dedupKey: 'w' }]])), false);
  assert.strictEqual(await exported(counted(2, [[other], [other]])), null);
  assert.strictEqual(await exported((tab) => { counted(2, [[other]])(tab); tab.albums[0][0].shared = false; tab.links = [['a1']]; }), null);
});

test('only code 3 or 5 says a shared link is not an album', async () => {
  const rejected = (code) => exported((tab) => { tab.links = [['alice-key']]; tab.reject = (rpcid) => rpcid === 'snAcKc' && code; });
  assert.strictEqual(await rejected(5), true);
  for (const code of [4, 7, 13, 14, 16]) assert.strictEqual(await rejected(code), null, `code ${code}`);
});

test('a shared link rejected after its first page leaves membership unknown', async () => {
  assert.strictEqual(await exported((tab) => {
    tab.links = [['l1']];
    tab.albumItems.l1 = [[other], [copy]];
    tab.reject = (rpcid, asked) => rpcid === 'snAcKc' && asked[1] === 1 && 3;
  }), null);
});

for (const [name, setup] of [
  ['shared link', (tab) => { tab.links = [[undefined]]; }],
  ['listed album', (tab) => { tab.albums = [[{ key: undefined }]]; }],
  ['shared album item', sharedAlbum([{ dedupKey: 'y' }])],
]) {
  test(`membership is unknown after a ${name} without a mediaKey`, async () => {
    assert.strictEqual(await exported(setup), null);
  });
}

// An export stopped while the shared index is half built.
async function halfBuilt() {
  const app = load();
  app.tab.albums = [[{ key: 'a0', shared: true }, { key: 'a9', shared: true }]];
  app.tab.respond = (rpcid) => { if (rpcid === 'snAcKc') app.page.button('Stop').click(); };
  await app.export();
  app.tab.respond = null;
  app.tab.albums[0].push({ key: 'a1', shared: true });
  app.tab.albumItems.a1 = [[same]];
  return app;
}

test('a half-built shared index is resumed within an hour and built again after it', async () => {
  const soon = await halfBuilt();
  await soon.export();
  assert.strictEqual(flag(soon), false);
  const late = await halfBuilt();
  late.advance(3600 * 1000 + 60000);
  await late.export();
  assert.strictEqual(flag(late), true);
});

test('an export whose shared index another tab replaced stops', async () => {
  const app = load();
  const otherTab = await load(app.indexedDB).storeFor(ALICE);
  sharedAlbum([same])(app.tab);
  app.tab.respond = (rpcid) => { if (rpcid === 'snAcKc') otherTab.sharedRestart({ startedAt: 1, done: false }); };
  await app.export();
  assert.match(app.log(), /another tab replaced the shared-album index/);
  assert.deepStrictEqual(app.page.downloads, []);
});

test('keys and state of an old shared index are replaced together', async () => {
  const app = load();
  sharedAlbum([same])(app.tab);
  await app.export();
  const keys = () => app.indexedDB.dump(nameFor(ALICE)).stores.shared;
  const before = keys();
  app.advance(2 * 3600 * 1000);
  app.indexedDB.failWrites.add('meta');
  await app.export();
  assert.match(app.log(), /error: QuotaExceededError/);
  assert.deepStrictEqual(keys(), before);
});

test('shared keys another tab empties during the file info are still exported', async () => {
  const app = load();
  const otherTab = await load(app.indexedDB).storeFor(ALICE);
  sharedAlbum([same])(app.tab);
  app.tab.respond = (rpcid) => { if (rpcid === 'EWgK9e') otherTab.clear('shared'); };
  await app.export();
  assert.deepStrictEqual(app.indexedDB.dump(nameFor(ALICE)).stores.shared, []);
  assert.strictEqual(flag(app), true);
});

test('a shared index another tab is rebuilding exports as unknown', async () => {
  const app = load();
  const otherTab = await load(app.indexedDB).storeFor(ALICE);
  await app.export();
  const box = app.page.textarea();
  let text = box.value;
  // the other tab writes between "this index is fresh" and the read of its keys
  Object.defineProperty(box, 'value', {
    get: () => text,
    set: (v) => { if (/reusing it\n$/.test(v)) otherTab.sharedRestart({ startedAt: 1, done: false }); text = v; },
  });
  await app.export();
  assert.strictEqual(flag(app, 1), null);
});

const zipKeys = (app) => app.tab.sent.filter((c) => c.rpcid === 'yCLA7').map((c) => JSON.parse(c.payload)[0].map((k) => k[0]));
const ten = Array.from({ length: 10 }, (_, i) => `k${i}`);
async function download(app, gb, first = '') {
  app.page.input('zip size GB').value = gb;
  app.page.input('first N zips only (pilot)').value = first;
  await app.press('Start download');
}

test('changing the zip size skips no item and repeats none', async () => {
  const app = load();
  await app.loadDownloadPlan({ ...downloadPlan(ALICE), downloads: ten.map((mediaKey) => ({ mediaKey, size: 20 * 1024 ** 2 })) });
  await download(app, '0.05', '1');
  await download(app, '2');
  assert.deepStrictEqual(zipKeys(app), [ten.slice(0, 2), ten.slice(2)]);
});

test('download progress saved as zip numbers is ignored', async () => {
  const app = load();
  const p = downloadPlan(ALICE);
  await app.loadDownloadPlan(p);
  await (await app.storeFor(ALICE)).metaSet(`dl:${p.createdMs}`, { done: [0] });
  await download(app, '2');
  assert.deepStrictEqual(zipKeys(app), [['k1']]);
});

test('a plan that expired after loading is not started', async () => {
  const app = await readyToTrash(['k1']);
  app.advance(8 * DAY);
  await app.press('Start trash');
  assert.match(app.log(), /error: plan is older than 7 days/);
  assert.doesNotMatch(app.log(), /trashing 1 item/);
  assert.strictEqual(app.page.input('type count to confirm').value, '1');
  assert.deepStrictEqual(app.tab.sent, []);
});

test('a plan that expires during a run stops before the next batch', async () => {
  const app = await readyToTrash(thirty);
  app.tab.respond = (rpcid) => { if (rpcid === 'XwAOJf') app.advance(8 * DAY); };
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 1);
  assert.strictEqual(logOf(app).length, 25);
  assert.match(app.log(), /error: plan is older than 7 days/);
});

test('one typed count confirms one run', async () => {
  const app = await readyToTrash(['k1', 'k2', 'k3', 'k4']);
  app.page.input('first N only (pilot)').value = '2';
  await trash(app, 2);
  await app.press('Start trash');
  assert.strictEqual(sends(app).length, 1);
  assert.match(app.log(), /type 2 in the confirm box/);
});

test('an empty library page with a continuation does not end the listing', async () => {
  const app = load();
  app.tab.raw = (rpcid, asked) => (rpcid === 'lcxiM' && !asked[0] ? [[], 'next', String(TS + 1000)] : undefined);
  await app.export();
  assert.deepStrictEqual(app.page.downloads[0].data.records.map((r) => r.mediaKey), ['alice-key']);
});

test('empty library pages that do not advance stop the listing', { timeout: 5000 }, async () => {
  const app = load();
  app.tab.raw = (rpcid) => {
    if (rpcid !== 'lcxiM') return undefined;
    if (calls(app).length > 5) app.page.button('Stop').click();
    return [[], 'next', null];
  };
  await app.export();
  assert.match(app.log(), /error: Google repeated a page/);
  assert.strictEqual(meta(app, `list:y${YEAR}`).done, false);
});

// Exports `n` items; batch info returns names except for the batches in `miss`.
async function batches(n, miss) {
  const app = load();
  const ids = Array.from({ length: n }, (_, i) => `m${String(i).padStart(3, '0')}`);
  for (const id of ids) app.tab.items[id] = item(id);
  let batch = 0;
  app.tab.raw = (rpcid, asked) => {
    if (rpcid === 'lcxiM') return [ids.map((id) => [id, [null, 1, 1], TS, `${id}-dedup`, 0, null, null, [], {}]), null, null];
    if (rpcid !== 'EWgK9e') return undefined;
    const names = !miss.includes(batch++);
    return [[null, asked[0][0][0].map(([k]) => [k, [null, null, null, names ? `${k}.jpg` : null]])]];
  };
  await app.export();
  assert.ok(app.page.downloads[0].data.records.every((r) => r.fileName === `${r.mediaKey}.jpg`));
  return { app, batchCalls: batch, itemCalls: calls(app).filter((c) => c === 'fDcn4b').length };
}

test('one batch without filenames falls back for that batch only', async () => {
  const { app, batchCalls, itemCalls } = await batches(101, [0]);
  assert.deepStrictEqual([batchCalls, itemCalls, meta(app, 'infoMode2')], [2, 100, undefined]);
});

test('batch mode is left only after 3 misses in a row', async () => {
  const apart = await batches(401, [0, 2, 3]);
  assert.deepStrictEqual([apart.batchCalls, meta(apart.app, 'infoMode2')], [5, undefined]);
  const inARow = await batches(401, [0, 1, 2]);
  assert.deepStrictEqual([inARow.batchCalls, inARow.itemCalls, meta(inARow.app, 'infoMode2')], [3, 401, 'item']);
});

// The shared-album state v0.7 saved for a finished index: no startedAt.
test('a finished shared index from v0.7 is built again', async () => {
  const app = load();
  const s = await app.storeFor(ALICE);
  await s.metaSet('shared', { albums: [], albumsDone: true, linksDone: true, links: [], idx: 0, cursor: null, done: true, failed: false, finishedAt: Date.now() });
  sharedAlbum([same])(app.tab);
  await app.export();
  assert.strictEqual(flag(app), true);
});

test('membership is unknown after a shared album item without a dedupKey', async () => {
  assert.strictEqual(await exported(sharedAlbum([{ mediaKey: 'album-only-key' }])), null);
});

test('membership is unknown when a listed shared album has no item count', async () => {
  for (const count of [undefined, null, '1']) assert.strictEqual(await exported(counted(count, [[other]])), null, `count ${count}`);
  assert.strictEqual(await exported((tab) => { tab.links = [['l1']]; tab.albumItems.l1 = [[other]]; }), false);
  // a linked album that is listed keeps its count
  assert.strictEqual(await exported((tab) => { tab.albums = [[{ key: 'a1' }]]; tab.links = [['a1']]; tab.albumItems.a1 = [[other]]; }), false);
});

test('each shared album is counted on its own', async () => {
  assert.strictEqual(await exported((tab) => {
    tab.albums = [[{ key: 'a1', shared: true, count: 2 }, { key: 'a2', shared: true, count: 2 }]];
    tab.albumItems.a1 = [[other, { mediaKey: 'z', dedupKey: 'w' }]];
    tab.albumItems.a2 = [[copy]];
  }), null);
});

test('a failed shared index is built again at once, and the export says it is unknown', async () => {
  const app = load();
  sharedAlbum([same])(app.tab);
  app.tab.reject = (rpcid) => rpcid === 'snAcKc' && 14;
  await app.export();
  assert.strictEqual(flag(app), null);
  assert.match(app.log(), /WARNING: .*album membership is unknown and `match` will keep every item/);
  app.tab.reject = null;
  const at = app.log().length;
  await app.export();
  assert.strictEqual(flag(app, 1), true);
  assert.doesNotMatch(app.log().slice(at), /WARNING|reusing/);
});

test('a half-built shared index that already failed is not resumed', async () => {
  const app = load();
  app.tab.albums = [[{ key: 'a0', shared: true, count: 1 }, { key: 'a9', shared: true, count: 0 }]];
  app.tab.respond = (rpcid) => { if (rpcid === 'snAcKc' && app.tab.sent.filter((c) => c.rpcid === rpcid).length === 2) app.page.button('Stop').click(); };
  await app.export();
  assert.strictEqual(meta(app, 'shared').failed, true);
  app.tab.respond = null;
  app.tab.albumItems.a0 = [[same]];
  await app.export();
  assert.strictEqual(flag(app), true);
});

test('shared state and keys are read in one transaction', async () => {
  const app = load();
  const otherTab = await load(app.indexedDB).storeFor(ALICE);
  sharedAlbum([same])(app.tab);
  await app.export();
  const box = app.page.textarea();
  let text = box.value;
  // the other tab's rebuild is queued right behind the first transaction of the read
  Object.defineProperty(box, 'value', {
    get: () => text,
    set: (v) => {
      if (/reusing it\n$/.test(v)) {
        app.indexedDB.faults.onTransaction = () => {
          app.indexedDB.faults.onTransaction = () => {};
          otherTab.sharedRestart({ startedAt: 1, done: false });
        };
      }
      text = v;
    },
  });
  await app.export();
  assert.strictEqual(flag(app, 1), true);
});

test('a per-item mode saved by v0.7 is ignored', async () => {
  const app = load();
  await (await app.storeFor(ALICE)).metaSet('infoMode', 'item');
  await app.export();
  assert.ok(calls(app).includes('EWgK9e'));
  assert.ok(!calls(app).includes('fDcn4b'));
});

test('empty library pages that alternate stop the listing', { timeout: 5000 }, async () => {
  const app = load();
  let n = 0;
  app.tab.raw = (rpcid) => {
    if (rpcid !== 'lcxiM') return undefined;
    if (++n > 20) app.page.button('Stop').click();
    return [[], n % 2 ? 'a' : 'b', null];
  };
  await app.export();
  assert.match(app.log(), /error: Google repeated a page/);
  assert.strictEqual(n, 3);
});

test('a plan without a numeric creation time is refused', async () => {
  for (const createdMs of ['2015-01-01', {}, [Date.now()]]) {
    refused(await loadWith((p) => { p.createdMs = createdMs; }), /plan refused: plan has no valid creation time/);
  }
});

test('a plan dated more than a day ahead is refused', async () => {
  refused(await loadWith((p) => { p.createdMs += DAY + 60000; }), /plan refused: plan is dated in the future/);
  assert.match((await loadWith((p) => { p.createdMs += DAY - 60000; })).log(), /plan loaded/);
});

// ---------- listing again ----------

// Google lists `pages` of library ids, the last without a continuation.
const library = (app, ...pages) => {
  app.tab.raw = (rpcid, asked) => {
    if (rpcid === 'EWgK9e') return [[null, asked[0][0][0].map(([k]) => [k, [null, null, null, `${k}.jpg`]])]];
    if (rpcid !== 'lcxiM') return undefined;
    const n = asked[0] || 0;
    const items = pages[n].map((id) => [id, [null, 1, 1], TS, `${id}-dedup`, 0, null, null, [], {}]);
    return n + 1 < pages.length ? [items, n + 1, String(TS)] : [items, null, null];
  };
};
const listings = (app) => calls(app).filter((c) => c === 'lcxiM').length;
const lastExport = (app) => app.page.downloads.at(-1).data.records.map((r) => r.mediaKey);
const records = (app) => app.indexedDB.dump(nameFor(ALICE)).stores.records.map((r) => r.mediaKey);
const listed = async (...ids) => {
  const app = load();
  library(app, ids);
  await app.export();
  return app;
};

test('a listing is repeated after 7 days, not before', async () => {
  const app = await listed('a');
  library(app, ['b', 'a']);
  app.advance(7 * DAY - 60000);
  await app.export();
  assert.deepStrictEqual([listings(app), lastExport(app)], [1, ['a']]);
  assert.match(app.log(), /listing for y2015 already done/);
  assert.doesNotMatch(app.log(), /listing it again/);
  app.advance(120000);
  await app.export();
  assert.deepStrictEqual([listings(app), lastExport(app)], [2, ['a', 'b']]);
  assert.match(app.log(), /listing for y2015 is older than 7 days or of unknown age; listing it again/);
});

const listState = (app) => meta(app, `list:y${YEAR}`);
const setListState = (app, v) => app.indexedDB.add(nameFor(ALICE), 'meta', { k: `list:y${YEAR}`, v });
const pagesAsked = (app, from) => app.tab.sent.slice(from).filter((c) => c.rpcid === 'lcxiM').map((c) => JSON.parse(c.payload)[0]);
// An Export stopped after the first of two pages.
async function halfListed() {
  const app = load();
  library(app, ['a'], ['b']);
  app.tab.respond = (rpcid) => { if (rpcid === 'lcxiM') app.page.button('Stop').click(); };
  await app.export();
  app.tab.respond = null;
  assert.strictEqual(listState(app).pageId, 1);
  return app;
}

test('an unfinished listing resumes within 7 days of its start', async () => {
  const app = await halfListed();
  app.advance(7 * DAY - 60000);
  const before = app.tab.sent.length;
  await app.export();
  assert.deepStrictEqual(pagesAsked(app, before), [1]);
  assert.deepStrictEqual(lastExport(app), ['a', 'b']);
});

test('an unfinished listing older than 7 days, or without a start time, begins again', async () => {
  for (const age of [(app) => app.advance(7 * DAY + 60000), (app) => { const { startedAt, ...v08 } = listState(app); setListState(app, v08); }]) {
    const app = await halfListed();
    age(app);
    const before = app.tab.sent.length;
    await app.export();
    assert.deepStrictEqual(pagesAsked(app, before), [null, 1]);
    assert.deepStrictEqual(lastExport(app), ['a', 'b']);
  }
});

test('a finished listing without a start time is repeated', async () => {
  const app = await listed('a');
  const { startedAt, ...v08 } = listState(app);
  setListState(app, v08);
  library(app, ['a', 'b']);
  await app.export();
  assert.deepStrictEqual(lastExport(app), ['a', 'b']);
});

test('the age of a listing counts from its start, not its end', async () => {
  const app = await halfListed();
  app.advance(6 * DAY);
  await app.export();
  assert.strictEqual(listState(app).done, true);
  app.advance(DAY + 60000);
  const before = app.tab.sent.length;
  await app.export();
  assert.deepStrictEqual(pagesAsked(app, before), [null, 1]);
});

test('a listing dated ahead of the clock begins again', async () => {
  const app = await halfListed();
  await app.export();
  app.advance(-DAY);
  const before = app.tab.sent.length;
  await app.export();
  assert.deepStrictEqual(pagesAsked(app, before), [null, 1]);
});

test('a repeated listing adds new items and keeps missing ones and the file info', async () => {
  const app = await listed('a', 'b');
  library(app, ['a', 'c']);
  app.advance(8 * DAY);
  const before = app.tab.sent.length;
  await app.export();
  assert.deepStrictEqual(lastExport(app), ['a', 'b', 'c']);
  assert.deepStrictEqual(app.page.downloads.at(-1).data.records.map((r) => r.fileName), ['a.jpg', 'b.jpg', 'c.jpg']);
  const asked = app.tab.sent.slice(before).filter((c) => c.rpcid === 'EWgK9e').map((c) => JSON.parse(c.payload)[0][0][0].flat());
  assert.deepStrictEqual(asked, [['c']]);
});

for (const [name, reply] of [
  ['with an empty page', [[], null, null]],
  ['with a reply holding nothing', []],
  ['after its first item', [[['a', [null, 1, 1], TS, 'a-dedup', 0, null, null, [], {}]], null, null]],
]) {
  test(`a repeat that ends ${name} leaves every record in the export`, async () => {
    const app = await listed('a', 'b', 'c');
    app.tab.raw = (rpcid) => (rpcid === 'lcxiM' ? reply : undefined);
    app.advance(8 * DAY);
    await app.export();
    assert.strictEqual(listState(app).done, true);
    assert.strictEqual(app.page.downloads.length, 2);
    assert.deepStrictEqual(lastExport(app), ['a', 'b', 'c']);
  });
}

// Two copies of one file name: `match` needs both records to see that they claim one asset.
test('both same-name siblings are still exported after a truncated repeat', async () => {
  const app = load();
  const sibling = (id) => [id, [null, 1, 1], TS, `${id}-dedup`, 0, null, null, [], {}];
  let ids = ['one', 'two'];
  app.tab.raw = (rpcid, asked) => {
    if (rpcid === 'lcxiM') return [ids.map(sibling), null, null];
    return rpcid === 'EWgK9e' ? [[null, asked[0][0][0].map(([k]) => [k, [null, null, null, 'Trip.jpg']])]] : undefined;
  };
  await app.export();
  ids = ['one'];
  app.advance(8 * DAY);
  await app.export();
  assert.deepStrictEqual(app.page.downloads[1].data.records.map((r) => [r.mediaKey, r.fileName]), [['one', 'Trip.jpg'], ['two', 'Trip.jpg']]);
});

// ---------- retrying skipped and failed items ----------

// A plan made after everything the log holds so far.
const newerPlan = (app, ids) => {
  const times = app.indexedDB.dump(nameFor(ALICE)).stores.trashlog.map((e) => Date.parse(e.at) || 0);
  return { ...planOf(ids, 'B'), createdMs: Math.max(Date.now(), ...times) + 1 };
};
const reload = async (app, plan) => {
  const at = app.log().length;
  await app.loadPlan(plan);
  return app.log().slice(at);
};
const inShared = { 19: [albumRef(true)] };
// One run over k1 (skipped: shared album) and k2 (failed).
async function leftOut() {
  const app = await readyToTrash(['k1', 'k2']);
  app.tab.raw = (rpcid, asked) => (rpcid === 'fDcn4b' && asked[0] === 'k1' && app.shared
    ? [Object.assign([], { 0: 'k1', 2: 'k1.jpg', 11: 'k1-dedup', 19: [albumRef(true)], 27: [1] })] : undefined);
  app.shared = true;
  app.tab.reject = (rpcid) => rpcid === 'XwAOJf' && 3;
  app.first = planOf(['k1', 'k2'], 'A');
  await app.loadPlan(app.first);
  await trash(app, 2);
  assert.deepStrictEqual(logOf(app), [['k1', 'skipped'], ['k2', 'failed']]);
  app.tab.reject = null;
  app.shared = false;
  return app;
}

test('a later plan trashes what was skipped or failed, and says why it was left out', async () => {
  const app = await leftOut();
  const said = await reload(app, newerPlan(app, ['k1', 'k2']));
  assert.match(said, /2 items \(2 not yet processed\)/);
  assert.match(said, /2 item\(s\) left out before are tried again[^\n]*Before: skipped: in shared album \(1\); failed: XwAOJf rejected \(3\) \(1\)/);
  const before = app.tab.sent.length;
  await trash(app, 2);
  assert.deepStrictEqual(calls(app).slice(before), ['fDcn4b', 'fDcn4b', 'XwAOJf']);
  assert.deepStrictEqual(JSON.parse(sends(app).at(-1).payload), [null, 1, ['k1-dedup', 'k2-dedup'], 3]);
  assert.deepStrictEqual(logOf(app), [['k1', 'trashed'], ['k2', 'trashed']]);
});

test('a retried item that still fails the re-check is not sent, and that plan leaves it alone', async () => {
  const app = await leftOut();
  app.shared = true;
  const plan = newerPlan(app, ['k1']);
  await app.loadPlan(plan);
  const before = sends(app).length;
  await trash(app, 1);
  assert.strictEqual(sends(app).length, before);
  assert.deepStrictEqual([entry(app, 'k1').status, entry(app, 'k1').reason], ['skipped', 'in shared album']);
  assert.match(await reload(app, plan), /1 items \(0 not yet processed\)/);
});

test('skipped and failed items are not retried by the plan that left them out', async () => {
  const app = await leftOut();
  const said = await reload(app, app.first);
  assert.match(said, /2 items \(0 not yet processed\)/);
  assert.doesNotMatch(said, /tried again/);
  const later = load(app.indexedDB);
  await later.loadPlan(app.first);
  assert.match(later.log(), /0 not yet processed/);
});

test('a plan dated ahead of this clock does not retry what it left out itself', async () => {
  const app = await readyToTrash(['k1']);
  const plan = { ...planOf(['k1']), createdMs: Date.now() + 3600 * 1000 };
  app.tab.ext = inShared;
  await app.loadPlan(plan);
  await trash(app, 1);
  assert.strictEqual(entry(app, 'k1').status, 'skipped');
  assert.match(await reload(app, plan), /0 not yet processed/);
  assert.match(await reload(app, { ...plan, createdMs: plan.createdMs - 1 }), /0 not yet processed/);
  assert.match(await reload(app, { ...plan, createdMs: plan.createdMs + 1 }), /1 not yet processed/);
});

const seeded = async (row, createdMs) => {
  const app = await readyToTrash(['k1']);
  app.indexedDB.add(nameFor(ALICE), 'trashlog', { ...logged('k1'), ...row });
  await app.loadPlan({ ...planOf(['k1']), createdMs });
  const n = Number(app.log().match(/\((\d+) not yet processed\)/)[1]);
  app.page.input('type count to confirm').value = String(n);
  await app.press('Start trash');
  return sends(app).length;
};

test('a trashed item is never sent again, however new the plan', async () => {
  const at = new Date(Date.now() - DAY).toISOString();
  assert.strictEqual(await seeded({ status: 'trashed', at }, Date.now()), 0);
});

test('a skipped or failed entry is retried only by a plan created after it', async () => {
  const ms = Date.now() - 3600 * 1000;
  for (const status of ['skipped', 'failed']) {
    const row = { status, at: new Date(ms).toISOString() };
    assert.deepStrictEqual([await seeded(row, ms - 1), await seeded(row, ms), await seeded(row, ms + 1)], [0, 0, 1], status);
  }
});

test('a log entry that cannot be read stays done', async () => {
  const at = new Date(Date.now() - DAY).toISOString();
  for (const time of [undefined, null, '', 'yesterday', '1', '2015', '2015-06-01', 0, Date.now() - DAY, {}]) {
    assert.strictEqual(await seeded({ status: 'skipped', at: time }, Date.now()), 0, `at ${JSON.stringify(time)}`);
  }
  for (const status of [undefined, null, '', 'Skipped', 'done']) {
    assert.strictEqual(await seeded({ status, at }, Date.now()), 0, `status ${status}`);
  }
  for (const planMs of [null, '1', {}, NaN]) {
    assert.strictEqual(await seeded({ status: 'skipped', at, planMs }, Date.now()), 0, `planMs ${planMs}`);
  }
});

test('new items go first, then retries, then unknown, on load and after a run', async () => {
  const ids = ['unsure', 'retry', 'new1', 'new2'];
  const app = await readyToTrash(ids);
  const at = new Date(Date.now() - DAY).toISOString();
  for (const [id, status] of [['unsure', 'unknown'], ['retry', 'failed']]) app.indexedDB.add(nameFor(ALICE), 'trashlog', { ...logged(id), status, at });
  await app.loadPlan(planOf(ids));
  for (let i = 0; i < 4; i++) await pilot(app, 1);
  assert.deepStrictEqual(sentKeys(app), ['new1', 'new2', 'retry', 'unsure'].map((id) => [`${id}-dedup`]));
});

test('a retry without a clear answer is logged unknown', async () => {
  const app = await leftOut();
  await app.loadPlan(newerPlan(app, ['k2']));
  loseTrashReplies(app, () => app.page.button('Stop').click());
  await trash(app, 1);
  assert.strictEqual(entry(app, 'k2').status, 'unknown');
});

test('pressing Start again after a run does not retry what it left out', async () => {
  const app = await leftOut();
  const before = app.tab.sent.length;
  await trash(app, 2);
  assert.match(app.log(), /type 0 in the confirm box/);
  assert.strictEqual(app.tab.sent.length, before);
});
