'use strict';

// Minimal in-memory IndexedDB: versioned open with upgrade/abort, keyPath object
// stores, get/getAll/put/clear. Values are structured-cloned in and out.

const later = (fn) => setImmediate(fn);
const fail = (name, message) => Object.assign(new Error(message || name), { name });

function request(run) {
  const rq = {};
  later(() => {
    try { rq.result = run(); } catch (e) { rq.error = e; if (rq.onerror) rq.onerror({ preventDefault() {} }); return; }
    if (rq.onsuccess) rq.onsuccess();
  });
  return rq;
}

function objectStore(data, name, mode) {
  const s = data.stores.get(name);
  if (!s) throw fail('NotFoundError', `no store ${name}`);
  const writable = () => { if (mode !== 'readwrite') throw fail('ReadOnlyError'); };
  return {
    get: (key) => request(() => structuredClone(s.rows.get(key))),
    getAll: () => request(() => structuredClone([...s.rows.keys()].sort().map((k) => s.rows.get(k)))),
    put: (value) => {
      writable();
      const v = structuredClone(value);
      s.rows.set(v[s.keyPath], v);
      return request(() => v[s.keyPath]);
    },
    clear: () => { writable(); s.rows.clear(); return request(() => undefined); },
  };
}

function connection(data, failWrites) {
  let closed = false;
  return {
    createObjectStore: (name, opts) => { data.stores.set(name, { keyPath: opts.keyPath, rows: new Map() }); },
    close: () => { closed = true; },
    transaction: (name, mode = 'readonly') => {
      if (closed) throw fail('InvalidStateError', 'connection is closed');
      // a failing write (full disk) keeps nothing and fires only `abort`
      const aborts = mode === 'readwrite' && failWrites.has(name);
      const target = aborts ? structuredClone(data) : data;
      const tx = { objectStore: (n) => objectStore(target, n, mode) };
      later(() => later(() => {
        if (!aborts) return tx.oncomplete && tx.oncomplete();
        tx.error = fail('QuotaExceededError');
        if (tx.onabort) tx.onabort();
      }));
      return tx;
    },
  };
}

function fakeIndexedDB() {
  const dbs = new Map();
  const failWrites = new Set(); // store names
  const failOpen = new Set(); // database names

  return {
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
        const data = existing || { version: 0, stores: new Map() };
        rq.result = connection(data, failWrites);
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
      const data = { version, stores: new Map() };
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
