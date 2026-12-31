'use strict';

// Minimal in-memory IndexedDB: versioned open with upgrade/abort, keyPath object stores,
// get/getAll/put/delete/clear. Values are structured-cloned in and out. Transactions queue
// across connections like the real thing (a readwrite one holds its stores until it ends),
// run one request per turn, auto-commit when none is left and apply writes only on commit.

const later = (fn) => setImmediate(fn);
const fail = (name, message) => Object.assign(new Error(message ?? name), { name });

const overlap = (a, b) => (a.mode === 'readwrite' || b.mode === 'readwrite') && a.scope.some((n) => b.scope.includes(n));

// Starts every queued transaction that no earlier unfinished one blocks.
function schedule(data) {
  data.queue.forEach((tx, i) => {
    if (tx.started || data.queue.slice(0, i).some((t) => overlap(t, tx))) return;
    tx.started = true;
    later(tx.step);
  });
}

function transaction(data, scope, mode, faults) {
  const requests = [];
  const written = new Set();
  let rows = null; // this transaction's copy, made when it starts
  let finished = false;
  const tx = { scope, mode, started: false };

  const finish = (error) => {
    finished = true;
    data.queue.splice(data.queue.indexOf(tx), 1);
    if (!error) for (const n of written) data.stores.get(n).rows = rows.get(n);
    schedule(data);
    if (!error) return tx.oncomplete && tx.oncomplete();
    tx.error = error === true ? null : error;
    return tx.onabort && tx.onabort();
  };

  tx.step = () => {
    if (finished) return undefined;
    rows = rows || new Map(scope.map((n) => [n, structuredClone(data.stores.get(n).rows)]));
    const next = requests.shift();
    if (!next) {
      // a failing write (full disk) keeps nothing and fires only `abort`
      const full = mode === 'readwrite' && scope.some((n) => faults.failWrites.has(n));
      return finish(full ? fail('QuotaExceededError', '') : null);
    }
    if (next.write && faults.failRequests.has(next.write)) {
      // the request fails: its error event reaches the transaction before tx.error is set
      next.rq.error = fail('QuotaExceededError', '');
      if (next.rq.onerror) next.rq.onerror({ preventDefault() {} });
      tx.error = null;
      if (tx.onerror) tx.onerror();
      return finish(next.rq.error);
    }
    if (next.read && mode === 'readonly' && faults.failReads.has(next.read)) {
      next.rq.error = fail('UnknownError', '');
      if (next.rq.onerror) next.rq.onerror({ preventDefault() {} });
      return finish(next.rq.error);
    }
    if (next.write) faults.onWrite(next.write);
    next.rq.result = next.run(rows);
    if (next.rq.onsuccess) next.rq.onsuccess();
    return later(tx.step);
  };

  const request = (run, write, read) => {
    if (finished) throw fail('TransactionInactiveError');
    const rq = {};
    requests.push({ rq, run, write, read });
    return rq;
  };

  tx.abort = () => {
    if (finished) throw fail('InvalidStateError');
    finish(true);
  };

  tx.objectStore = (name) => {
    if (!scope.includes(name)) throw fail('NotFoundError', `no store ${name} in this transaction`);
    const { keyPath } = data.stores.get(name);
    const writable = () => {
      if (mode !== 'readwrite') throw fail('ReadOnlyError');
      written.add(name);
    };
    return {
      get: (key) => request((r) => structuredClone(r.get(name).get(key)), undefined, name),
      getAll: () => request((r) => structuredClone([...r.get(name).keys()].sort().map((k) => r.get(name).get(k)))),
      put: (value) => {
        writable();
        const v = structuredClone(value);
        return request((r) => { r.get(name).set(v[keyPath], v); return v[keyPath]; }, name);
      },
      delete: (key) => { writable(); return request((r) => { r.get(name).delete(key); }, name); },
      clear: () => { writable(); return request((r) => { r.get(name).clear(); }, name); },
    };
  };
  return tx;
}

function connection(data, faults) {
  let closed = false;
  return {
    createObjectStore: (name, opts) => { data.stores.set(name, { keyPath: opts.keyPath, rows: new Map() }); },
    close: () => { closed = true; },
    transaction: (names, mode = 'readonly') => {
      if (closed) throw fail('InvalidStateError', 'connection is closed');
      const scope = [].concat(names);
      for (const n of scope) if (!data.stores.has(n)) throw fail('NotFoundError', `no store ${n}`);
      const tx = transaction(data, scope, mode, faults);
      data.queue.push(tx);
      schedule(data);
      faults.onTransaction();
      return tx;
    },
  };
}

function fakeIndexedDB() {
  const dbs = new Map();
  const failWrites = new Set(); // store names
  const failOpen = new Set(); // database names
  // failReads: store names whose get() fails in a readonly transaction;
  // failRequests: store names whose write requests fail; onWrite(store) runs as one is applied,
  // onTransaction() as one is queued
  const faults = { failWrites, failRequests: new Set(), failReads: new Set(), onWrite: () => {}, onTransaction: () => {} };

  return {
    faults,
    failWrites,
    failOpen,
    open(name, version) {
      const rq = {};
      later(() => {
        if (failOpen.has(name)) { rq.error = fail('UnknownError'); return rq.onerror({ preventDefault() {} }); }
        const existing = dbs.get(name);
        const current = existing ? existing.version : 0;
        const target = version === undefined ? current || 1 : version;
        if (target < current) { rq.error = fail('VersionError'); return rq.onerror({ preventDefault() {} }); }
        const data = existing || { version: 0, stores: new Map(), queue: [] };
        rq.result = connection(data, faults);
        if (target > current) {
          let aborted = false;
          rq.transaction = { abort: () => { aborted = true; } };
          dbs.set(name, data);
          data.version = target;
          if (rq.onupgradeneeded) rq.onupgradeneeded();
          if (aborted) {
            if (existing) data.version = current; else dbs.delete(name);
            rq.error = fail('AbortError');
            return rq.onerror({ preventDefault() {} });
          }
        }
        rq.onsuccess();
      });
      return rq;
    },

    names: () => [...dbs.keys()].sort(),

    // test helpers
    add(name, store, row) {
      const s = dbs.get(name).stores.get(store);
      s.rows.set(row[s.keyPath], structuredClone(row));
    },
    seed(name, version, stores) {
      const data = { version, stores: new Map(), queue: [] };
      for (const [store, { keyPath, rows }] of Object.entries(stores)) {
        data.stores.set(store, { keyPath, rows: new Map(rows.map((r) => [r[keyPath], structuredClone(r)])) });
      }
      dbs.set(name, data);
    },
    dump(name) {
      const data = dbs.get(name);
      if (!data) return null;
      const stores = {};
      for (const [store, s] of data.stores) stores[store] = structuredClone([...s.rows.keys()].sort().map((k) => s.rows.get(k)));
      return { version: data.version, stores };
    },
  };
}

module.exports = { fakeIndexedDB };
