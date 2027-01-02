// Bloodmist-in-a-Browser Dedicated Web Worker
// Loads zero-import pure-Blood bloodmist_browser.wasm (h1 + bloodkey + bsqlite + b4 4+2 RS + pkg/lua)
// and persists the live SQLite 3 database image in IndexedDB across reloads.

const IDB_NAME = 'bloodmist-browser-v1';
const IDB_STORE = 'state';
const IDB_KEY = 'sqlite_img';
const OUT_CAP = 262144; // 256 KiB response buffer

const enc = new TextEncoder();
const dec = new TextDecoder();

let ex = null;
let handle = 0n;
let outPtr = 0;
let bootMs = 0;
let wasmBytesLen = 0;

function openIdb() {
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => {
        if (!req.result.objectStoreNames.contains(IDB_STORE)) {
          req.result.createObjectStore(IDB_STORE);
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function idbGet() {
  const db = await openIdb();
  if (!db) return null;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, 'readonly');
      const req = tx.objectStore(IDB_STORE).get(IDB_KEY);
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function idbPut(bytes) {
  const db = await openIdb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, 'readwrite');
      tx.objectStore(IDB_STORE).put(bytes, IDB_KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch {
      resolve();
    }
  });
}

async function idbClear() {
  const db = await openIdb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, 'readwrite');
      tx.objectStore(IDB_STORE).delete(IDB_KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch {
      resolve();
    }
  });
}

function exportSqliteBytes() {
  const len = ex.bm_sqlite_len(handle);
  if (len === 0) return new Uint8Array(0);
  const ptr = ex.blood_alloc(len, 1);
  const copied = ex.bm_export_sqlite(handle, ptr, len);
  const copy = new Uint8Array(ex.memory.buffer, ptr, copied).slice();
  ex.blood_free(ptr, len, 1);
  return copy;
}

function importSqliteBytes(bytes) {
  if (!bytes || bytes.byteLength < 100) return false;
  const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  const ptr = ex.blood_alloc(u8.length, 1);
  new Uint8Array(ex.memory.buffer, ptr, u8.length).set(u8);
  const ok = ex.bm_import_sqlite(handle, ptr, u8.length);
  ex.blood_free(ptr, u8.length, 1);
  return ok === 1;
}

async function boot(restorePersistence = true) {
  const t0 = performance.now();
  if (!ex) {
    const resp = await fetch('./bloodmist_browser.wasm');
    if (!resp.ok) throw new Error(`Failed to fetch bloodmist_browser.wasm: HTTP ${resp.status}`);
    const buf = await resp.arrayBuffer();
    wasmBytesLen = buf.byteLength;
    const mod = await WebAssembly.compile(buf);
    const inst = await WebAssembly.instantiate(mod, {});
    ex = inst.exports;
    outPtr = ex.blood_alloc(OUT_CAP, 1);
  }
  if (handle !== 0n) {
    ex.bm_close(handle);
    handle = 0n;
  }
  handle = ex.bm_open(BigInt(Date.now()));
  let restored = false;
  if (restorePersistence) {
    const saved = await idbGet();
    if (saved) restored = importSqliteBytes(saved);
  }
  bootMs = performance.now() - t0;
  return { bootMs, wasmBytesLen, restored, sqliteBytes: ex.bm_sqlite_len(handle) };
}

function handleHttp(method, url, bodyText) {
  const bodyBytes = enc.encode(bodyText || '');
  const headText = `${method} ${url} HTTP/1.1\r\nHost: bloodmist.local\r\nContent-Length: ${bodyBytes.length}\r\n\r\n`;
  const headBytes = enc.encode(headText);
  const totalLen = headBytes.length + bodyBytes.length;

  const inPtr = ex.blood_alloc(totalLen, 1);
  const mem = new Uint8Array(ex.memory.buffer);
  mem.set(headBytes, inPtr);
  mem.set(bodyBytes, inPtr + headBytes.length);

  const t0 = performance.now();
  const n = ex.bm_handle(handle, BigInt(Date.now()), inPtr, totalLen, outPtr, OUT_CAP);
  const ms = performance.now() - t0;

  // Re-read memory.buffer in case WASM linear memory grew during bm_handle
  const rawResp = dec.decode(new Uint8Array(ex.memory.buffer, outPtr, n));
  ex.blood_free(inPtr, totalLen, 1);

  const sep = rawResp.indexOf('\r\n\r\n');
  if (sep < 0) {
    return { status: 500, headers: { 'Content-Type': 'application/json' }, body: '{"ok":false,"error":"malformed_wasm_response"}', ms };
  }
  const headLines = rawResp.slice(0, sep).split('\r\n');
  const status = parseInt((headLines[0].split(' ')[1]) || '200', 10);
  const headers = {};
  for (let i = 1; i < headLines.length; i++) {
    const idx = headLines[i].indexOf(':');
    if (idx > 0) {
      headers[headLines[i].slice(0, idx).trim()] = headLines[i].slice(idx + 1).trim();
    }
  }
  const body = rawResp.slice(sep + 4);
  return { status, headers, body, ms, sqliteBytes: ex.bm_sqlite_len(handle) };
}

const readyPromise = boot(true)
  .then((info) => {
    self.postMessage({ type: 'ready', ...info });
    return info;
  })
  .catch((err) => {
    self.postMessage({ type: 'boot_error', error: String(err) });
  });

self.onmessage = async (ev) => {
  const msg = ev.data || {};
  await readyPromise;

  if (msg.type === 'http') {
    try {
      const res = handleHttp(msg.method || 'GET', msg.url || '/health', msg.body || '');
      // Persist SQLite image asynchronously on write paths
      if ((msg.method === 'POST' || msg.method === 'PUT' || msg.method === 'DELETE') &&
          (msg.url.includes('/d1/') || msg.url.includes('/sql/') || msg.url.includes('/do/'))) {
        idbPut(exportSqliteBytes());
      }
      self.postMessage({ type: 'http_reply', id: msg.id, ...res });
    } catch (err) {
      self.postMessage({
        type: 'http_reply',
        id: msg.id,
        status: 500,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ok: false, error: String(err) }),
        ms: 0,
      });
    }
    return;
  }

  if (msg.type === 'export_sqlite') {
    const bytes = exportSqliteBytes();
    self.postMessage({ type: 'sqlite_exported', id: msg.id, bytes }, [bytes.buffer]);
    return;
  }

  if (msg.type === 'reset') {
    await idbClear();
    const info = await boot(false);
    self.postMessage({ type: 'reset_done', id: msg.id, ...info });
  }
};
