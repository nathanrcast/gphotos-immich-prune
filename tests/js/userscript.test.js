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
  const tab = { account: ALICE, sent: [], onSleep: null, respond: null, confirm: true, asked: [] };
  let who; // answers belong to whoever signed the request
  const answers = {
    lcxiM: () => [[libraryItem(who)], null, null],
    Z5xsfc: () => [[], null],
    F2A0H: () => [[], null],
    EWgK9e: () => [[null, [[`${who}-key`, [null, null, null, `${who}.jpg`, null, null, null, null, null, 10]]]]],
    fDcn4b: () => [[]],
  };
  const context = {
    console: { log() {}, error() {} },
    document: page.document, URL: page.URL, Blob: page.Blob,
    indexedDB, crypto: webcrypto, TextEncoder, AbortSignal, atob,
    location: { pathname: '/' },
    unsafeWindow: {
      get WIZ_global_data() { return { SNlM0e: `at:${tab.account}`, FdrFJe: 's', cfb2h: 'b', oPEP7c: tab.account }; },
    },
    confirm: (msg) => { tab.asked.push(msg); return tab.confirm; },
    setTimeout: (fn) => setImmediate(() => { if (tab.onSleep) tab.onSleep(); fn(); }),
    fetch: async (url, opts) => {
      const body = new URLSearchParams(opts.body);
      const [[[rpcid]]] = JSON.parse(body.get('f.req'));
      tab.sent.push({ rpcid, at: body.get('at'), payload: JSON.parse(body.get('f.req'))[0][0][1] });
      who = body.get('at').slice(3).split('@')[0];
      const status = (tab.respond && tab.respond(rpcid)) || 200;
      const line = JSON.stringify([['wrb.fr', rpcid, JSON.stringify(answers[rpcid]()), null, null, null]]);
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
  assert.deepStrictEqual(Object.values(indexedDB.dump(nameFor(BOB)).stores), [[], [], [], []]);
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
