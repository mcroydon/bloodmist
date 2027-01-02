// Bloodmist-in-a-Browser Fetch Bridge & Interactive Sandbox Controller
// Loaded synchronously BEFORE blood-dom.min.js so console_island.wasm routes
// every Bloodmist API request into the local zero-import bloodmist_browser.wasm Web Worker.
(function () {
  const API_PREFIXES = [
    '/health',
    '/api/',
    '/edge/',
    '/r2/',
    '/sql/',
    '/client/v4/',
    '/consensus/',
    '/do/',
    '/v1/',
  ];

  function isBloodmistRoute(rawUrl) {
    try {
      const u = new URL(rawUrl, window.location.origin);
      if (u.origin !== window.location.origin) return false;
      const p = u.pathname;
      return API_PREFIXES.some((pre) => (pre.endsWith('/') ? p.startsWith(pre) : p === pre));
    } catch {
      return false;
    }
  }

  const worker = new Worker('./worker.js');
  let nextId = 1;
  const pending = new Map();
  const state = {
    ready: false,
    bootMs: 0,
    wasmBytes: 0,
    sqliteBytes: 0,
    restored: false,
    requests: 0,
    lastMs: 0,
  };

  function rpc(payload) {
    const id = nextId++;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      worker.postMessage({ ...payload, id });
    });
  }

  function updateToolbar() {
    const elStatus = document.getElementById('bm-wasm-status');
    const elStats = document.getElementById('bm-wasm-stats');
    if (elStatus) {
      if (!state.ready) {
        elStatus.textContent = 'Booting zero-import bloodmist_browser.wasm...';
      } else {
        const tag = state.restored ? ' · IndexedDB restored' : '';
        elStatus.textContent = `100% local in your tab · 0 network calls · booted in ${state.bootMs.toFixed(1)} ms${tag}`;
      }
    }
    if (elStats && state.ready) {
      const sqKb = (state.sqliteBytes / 1024).toFixed(1);
      elStats.textContent = `Local reqs: ${state.requests} · Last: ${state.lastMs.toFixed(2)} ms · SQLite: ${sqKb} KiB`;
    }
  }

  let obsTimer = null;
  function scheduleObsRefresh() {
    if (obsTimer) return;
    obsTimer = setTimeout(async () => {
      obsTimer = null;
      await refreshObservability();
    }, 120);
  }

  worker.onmessage = (ev) => {
    const msg = ev.data || {};
    if (msg.type === 'ready') {
      state.ready = true;
      state.bootMs = msg.bootMs || 0;
      state.wasmBytes = msg.wasmBytesLen || 0;
      state.sqliteBytes = msg.sqliteBytes || 0;
      state.restored = Boolean(msg.restored);
      updateToolbar();
      scheduleObsRefresh();
      return;
    }
    if (msg.type === 'boot_error') {
      const elStatus = document.getElementById('bm-wasm-status');
      if (elStatus) elStatus.textContent = `WASM boot error: ${msg.error}`;
      return;
    }
    const entry = pending.get(msg.id);
    if (!entry) return;
    pending.delete(msg.id);
    entry.resolve(msg);
  };

  const nativeFetch = window.fetch.bind(window);
  window.fetch = async function bloodmistFetch(input, init) {
    const rawUrl = typeof input === 'string' ? input : (input && input.url ? input.url : '');
    if (!isBloodmistRoute(rawUrl)) {
      return nativeFetch(input, init);
    }

    const u = new URL(rawUrl, window.location.origin);
    const pathAndQuery = u.pathname + u.search;
    const method = ((init && init.method) || (typeof input !== 'string' && input && input.method) || 'GET').toUpperCase();
    let body = '';
    if (init && init.body != null) {
      body = typeof init.body === 'string' ? init.body : String(init.body);
    }

    const reply = await rpc({ type: 'http', method, url: pathAndQuery, body });
    const isBgPoll = pathAndQuery.startsWith('/v1/observability') || pathAndQuery.startsWith('/v1/logs') || (method === 'GET' && pathAndQuery === '/do/counter/lobby');
    if (!isBgPoll) {
      state.requests += 1;
      state.lastMs = reply.ms || 0;
      if (reply.sqliteBytes) state.sqliteBytes = reply.sqliteBytes;
      updateToolbar();
      scheduleObsRefresh();
    }

    return new Response(reply.body, {
      status: reply.status || 200,
      headers: reply.headers || { 'Content-Type': 'application/json; charset=utf-8' },
    });
  };

  async function refreshObservability() {
    const summaryEl = document.getElementById('bm-obs-summary');
    const tbody = document.getElementById('bm-obs-rows');
    if (!summaryEl || !tbody) return;
    try {
      const [mRes, lRes] = await Promise.all([
        rpc({ type: 'http', method: 'GET', url: '/v1/observability/summary', body: '' }),
        rpc({ type: 'http', method: 'GET', url: '/v1/logs', body: '' }),
      ]);
      const m = JSON.parse(mRes.body);
      const l = JSON.parse(lRes.body);
      summaryEl.textContent = `Requests: ${m.total_requests} · Lua runs: ${m.lua_runs} (traps: ${m.lua_traps}) · SQL queries: ${m.sql_queries} · R2 scrubs: ${m.r2_scrubs} (healed: ${m.r2_heals}) · KV RAM: ${m.kv_memory_bytes} B · VSR op #${m.vsr_op}`;
      tbody.innerHTML = '';
      const entries = (l.entries || []).slice(0, 10);
      if (entries.length === 0) {
        const tr = document.createElement('tr');
        tr.innerHTML = '<td colspan="5" class="muted-cell">Click any control above to record live in-browser spans.</td>';
        tbody.appendChild(tr);
        return;
      }
      for (const e of entries) {
        const tr = document.createElement('tr');
        const cls = e.status >= 400 ? 'status-err' : 'status-ok';
        tr.innerHTML = `<td>#${e.seq}</td><td><code>${escapeHtml(e.method)} ${escapeHtml(e.path)}</code></td><td>${escapeHtml(e.service)}</td><td class="${cls}">${e.status}</td><td>${escapeHtml(e.detail)}</td>`;
        tbody.appendChild(tr);
      }
    } catch {
      // ignore transient boot race
    }
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  async function runSqlInput() {
    const input = document.getElementById('bm-sql-input');
    const out = document.getElementById('bm-sql-output');
    if (!input || !out) return;
    const sql = input.value.trim();
    if (!sql) return;
    out.textContent = 'Executing in bsqlite (wasm32)...';
    const t0 = performance.now();
    const res = await window.fetch('/client/v4/accounts/local/d1/database/demo/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sql, params: [] }),
    });
    const text = await res.text();
    const dt = (performance.now() - t0).toFixed(2);
    try {
      const parsed = JSON.parse(text);
      out.textContent = `// HTTP ${res.status} · ${dt} ms (pure-Blood bsqlite on MemFs)\n` + JSON.stringify(parsed, null, 2);
    } catch {
      out.textContent = text;
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    const btnDownload = document.getElementById('bm-download-sqlite');
    if (btnDownload) {
      btnDownload.addEventListener('click', async () => {
        const res = await rpc({ type: 'export_sqlite' });
        const blob = new Blob([res.bytes], { type: 'application/x-sqlite3' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'bloodmist-browser.sqlite';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      });
    }

    const btnReset = document.getElementById('bm-reset-sandbox');
    if (btnReset) {
      btnReset.addEventListener('click', async () => {
        btnReset.disabled = true;
        btnReset.textContent = 'Resetting...';
        const info = await rpc({ type: 'reset' });
        state.bootMs = info.bootMs || 0;
        state.sqliteBytes = info.sqliteBytes || 0;
        state.restored = false;
        state.requests = 0;
        updateToolbar();
        window.location.reload();
      });
    }

    const btnSql = document.getElementById('bm-sql-run');
    if (btnSql) btnSql.addEventListener('click', runSqlInput);

    document.querySelectorAll('[data-sql-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const input = document.getElementById('bm-sql-input');
        if (input) {
          input.value = btn.getAttribute('data-sql-preset') || '';
          runSqlInput();
        }
      });
    });

    const btnTheme = document.getElementById('bm-theme-toggle');
    if (btnTheme) {
      btnTheme.addEventListener('click', () => {
        const cur = document.documentElement.dataset.theme;
        const next = cur === 'light' ? 'dark' : 'light';
        document.documentElement.dataset.theme = next;
        try { localStorage.setItem('bw-theme', next); } catch {}
      });
    }
  });
})();
