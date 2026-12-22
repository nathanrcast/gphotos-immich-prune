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

// Loads the script into its own context. `tab` is what the Google Photos page exposes.
function load(indexedDB = fakeIndexedDB()) {
  const page = fakeDom();
  // items: what fDcn4b knows by mediaKey; reject: makes Google refuse a call
  const tab = { account: ALICE, sent: [], onSleep: null, respond: null, reject: null, confirm: true, asked: [], items: {}, signedOut: false };
  let who; // answers belong to whoever signed the request
  let asked; // payload of the request being answered
  const answers = {
    lcxiM: () => [[libraryItem(who)], null, null],
    Z5xsfc: () => [[], null],
    F2A0H: () => [[], null],
    EWgK9e: () => [[null, [[`${who}-key`, [null, null, null, `${who}.jpg`, null, null, null, null, null, 10]]]]],
    fDcn4b: () => {
      const item = tab.items[asked[0]];
      if (!item) return [[]];
      const x = [];
      x[0] = asked[0]; x[2] = item.fileName; x[11] = item.dedupKey; x[27] = [1];
      return [x];
    },
    XwAOJf: () => [],
    yCLA7: () => ['token'],
    dnv2s: () => [[[[null, null, [['photos.zip', 'https://example.com/photos.zip', 1]]]]]],
  };
  const context = {
    console: { log() {}, error() {} },
    document: page.document, URL: page.URL, Blob: page.Blob,
    indexedDB, crypto: webcrypto, TextEncoder, AbortSignal, atob,
    location: { pathname: '/' },
    unsafeWindow: {
      get WIZ_global_data() { return tab.signedOut ? undefined : { SNlM0e: `at:${tab.account}`, FdrFJe: 's', cfb2h: 'b', oPEP7c: tab.account }; },
    },
    confirm: (msg) => { tab.asked.push(msg); return typeof tab.confirm === 'function' ? tab.confirm(msg) : tab.confirm; },
    setTimeout: (fn) => setImmediate(() => { if (tab.onSleep) tab.onSleep(); fn(); }),
    fetch: async (url, opts) => {
      const body = new URLSearchParams(opts.body);
      const [[[rpcid, payload]]] = JSON.parse(body.get('f.req'));
      tab.sent.push({ rpcid, at: body.get('at'), payload });
      asked = JSON.parse(payload);
      who = body.get('at').slice(3).split('@')[0];
      const status = (tab.respond && tab.respond(rpcid)) || 200;
      const refused = tab.reject && tab.reject(rpcid, asked);
      const answer = refused ? [null, null, null, [3]] : [JSON.stringify(answers[rpcid]()), null, null, null];
      const line = JSON.stringify([['wrb.fr', rpcid, ...answer]]);
      return { status, ok: status === 200, text: async () => `)]}'\n\n${line}\n` };
    },
  };
  const hooked = SCRIPT.replace(/\n}\)\(\);\s*$/, '\n  globalThis.__test = { run, api };\n})();\n');
  assert.notStrictEqual(hooked, SCRIPT);
  vm.runInNewContext(hooked, context);

  const app = {
    indexedDB, page, tab, ...context.__test,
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
  items: [{ mediaKey: 'k1', dedupKey: 'd1', fileName: 'one.jpg' }],
});
const downloadPlan = (account) => ({
  version: 1, kind: 'download', account, createdMs: Date.now(), downloads: [{ mediaKey: 'k1', size: 1 }],
});

test('progress saved by v0.4 resumes in the old database', async () => {
  const app = load(aliceProgress());
  await app.export();
  assert.strictEqual(JSON.parse(app.tab.sent.find((c) => c.rpcid === 'lcxiM').payload)[0], 'page-7');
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
  app.tab.respond = (rpcid) => { if (rpcid === 'fDcn4b') picked = app.loadPlan(planOf(['k1', 'k9'], 'B')); };
  await app.press('Start trash');
  await picked;
  assert.strictEqual(app.page.downloads[0].data.planHash, 'A');
  app.page.input('type count to confirm').value = '0';
  await app.press('Start trash');
  assert.match(app.log(), /type 1 in the confirm box/);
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
