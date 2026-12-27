/* ==========================================================================
   Stratos core — utilities, auth, shell, modals, palette and shared flows
   ========================================================================== */
(() => {
  'use strict';

  const S = (window.Stratos = window.Stratos || {});
  S.routes = {};

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ESC_MAP[c]);
  const icon = (name, cls = '') => `<svg class="icon ${cls}" aria-hidden="true"><use href="/assets/icons.svg#i-${name}"></use></svg>`;

  const COLOR_HEX = {
    teal: '#2dd4bf', violet: '#a78bfa', blue: '#60a5fa', amber: '#fbbf24',
    rose: '#fb7185', lime: '#a3e635', cyan: '#22d3ee', orange: '#fb923c',
  };
  const COLOR_NAMES = Object.keys(COLOR_HEX);
  const OS_META = {
    linux: { label: 'Linux', icon: 'terminal', color: '#fbbf24' },
    windows: { label: 'Windows', icon: 'app-window', color: '#60a5fa' },
    shared: { label: 'Shared', icon: 'hard-drive', color: '#2dd4bf' },
  };
  const DEFAULT_PATHS = { linux: '/home', windows: 'C:\\Users' };

  const state = {
    user: null,
    providers: { github_oauth: false },
    route: 'overview',
    nodes: {},
    overview: null,
    subsystems: null,
    instances: null,
    services: null,
    volumes: null,
    topology: null,
    events: null,
    pollTimer: null,
    logTimer: null,
    files: { defaults: null, node: 'linux', root: false, path: null },
    terminalPref: { node: 'linux', root: false },
    instanceFilter: 'all',
    activityQuery: '',
    activityStatus: 'all',
    serviceFilter: { linux: '', windows: '' },
    nodeTab: { linux: 'overview', windows: 'overview' },
    subsystemEdit: null,
    healthTab: 'checks',
    secrets: [],
    activeTerminalCleanup: null,
    reconnectTerminal: null,
  };
  S.state = state;

  let view = null;
  let modalOnClose = null;
  let clockTimer = null;
  let socket = null;

  // -----------------------------------------------------------------------
  // Formatting helpers
  // -----------------------------------------------------------------------

  const pad2 = (n) => String(n).padStart(2, '0');
  const fmtNum = (n, max = 2) => {
    const v = Number(n);
    if (!Number.isFinite(v)) return '—';
    return v.toLocaleString(undefined, { maximumFractionDigits: max });
  };
  const fmtCpu = (n) => {
    const v = Number(n);
    return Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100);
  };
  const fmtGb = (mb) => `${(Number(mb || 0) / 1024).toFixed(1)}`;
  const fmtUptime = (sec) => {
    let s = Math.max(0, Math.floor(Number(sec) || 0));
    const d = Math.floor(s / 86400); s -= d * 86400;
    const h = Math.floor(s / 3600); s -= h * 3600;
    const m = Math.floor(s / 60);
    if (d > 0) return `${d}d ${h}h`;
    if (h > 0) return `${h}h ${m}m`;
    return `${m}m`;
  };
  const toDate = (iso) => {
    if (iso instanceof Date) return iso;
    if (typeof iso === 'number') return new Date(iso);
    let s = String(iso || '');
    // .NET sometimes serialises dates as /Date(ms)/.
    const m = s.match(/^\/Date\((-?\d+)\)\/$/);
    if (m) return new Date(Number(m[1]));
    if (/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?$/.test(s)) s += 'Z';
    return new Date(s);
  };
  const timeAgo = (iso) => {
    const d = toDate(iso);
    if (!d || Number.isNaN(d.getTime())) return '—';
    const diff = Math.max(0, (Date.now() - d.getTime()) / 1000);
    if (diff < 8) return 'just now';
    if (diff < 60) return `${Math.floor(diff)}s ago`;
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    if (diff < 7 * 86400) return `${Math.floor(diff / 86400)}d ago`;
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  };
  const fmtDate = (iso) => {
    const d = toDate(iso);
    if (!d || Number.isNaN(d.getTime())) return '—';
    return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  };
  const fmtFullDate = (iso) => {
    const d = toDate(iso);
    if (!d || Number.isNaN(d.getTime())) return '—';
    return d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });
  };
  const truncate = (str, n = 48) => {
    const s = String(str ?? '');
    return s.length > n ? s.slice(0, Math.max(0, n - 1)) + '…' : s;
  };
  const fmtMB = (mb) => {
    const v = Number(mb || 0);
    if (v >= 1024) return `${(v / 1024).toFixed(v >= 10240 ? 0 : 1)} GB`;
    return `${Math.round(v)} MB`;
  };

  function parseEnvText(text) {
    const env = {};
    const lines = String(text || '').split(/\r?\n/);
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line || line.startsWith('#')) continue;
      const idx = line.indexOf('=');
      if (idx <= 0) throw new Error(`Environment line ${i + 1} must look like KEY=value`);
      const key = line.slice(0, idx).trim();
      const val = line.slice(idx + 1).trim();
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) throw new Error(`Invalid environment variable name "${key}" on line ${i + 1}`);
      env[key] = val;
    }
    return env;
  }

  function hexForSubsystem(subsystemId, fallback = '#5eead4') {
    const sub = (state.subsystems || []).find((s) => s.id === subsystemId);
    return sub ? (COLOR_HEX[sub.color] || fallback) : fallback;
  }

  function osChip(node, size = '') {
    const m = OS_META[node] || OS_META.linux;
    return `<span class="os-chip ${node} ${size === 'sm' ? 'sm' : ''}">${icon(m.icon)}${m.label}</span>`;
  }
  function osIco(node, size = '') {
    const m = OS_META[node] || OS_META.linux;
    return `<span class="os-ico ${node} ${size === 'sm' ? 'sm' : ''}">${icon(m.icon)}</span>`;
  }

  // -----------------------------------------------------------------------
  // API + toasts
  // -----------------------------------------------------------------------

  async function api(path, opts = {}) {
    const { method = 'GET', body, noAuthRedirect = false, headers = {} } = opts;
    const init = { method, credentials: 'same-origin', headers: { Accept: 'application/json', ...headers } };
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch('/api' + path, init);
    } catch (err) {
      throw new Error('Cannot reach the Stratos server. Check that it is still running.');
    }
    if (res.status === 401 && !noAuthRedirect && path !== '/auth/login') {
      showLogin('Your session has expired. Sign in again.');
      throw new Error('Your session has expired. Sign in again.');
    }
    let data = null;
    const ct = res.headers.get('content-type') || '';
    if (ct.includes('json')) data = await res.json().catch(() => null);
    else data = await res.text().catch(() => '');
    if (!res.ok) {
      let msg = '';
      if (data && typeof data.detail === 'string') msg = data.detail;
      else if (data && data.detail) msg = JSON.stringify(data.detail);
      else if (typeof data === 'string' && data.trim()) msg = data.trim().slice(0, 300);
      else msg = `Request failed (HTTP ${res.status})`;
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return data;
  }
  S.api = api;

  function toast(message, type = 'success', timeout = 4400) {
    const root = $('#toast-root');
    if (!root) return;
    const icons = { success: 'circle-check', error: 'circle-x', info: 'info', warn: 'triangle-alert' };
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.innerHTML = `${icon(icons[type] || 'info')}<div class="toast-msg">${esc(message)}</div><button class="toast-close" aria-label="Dismiss">${icon('x')}</button>`;
    const kill = () => {
      if (!el.isConnected) return;
      el.classList.add('out');
      setTimeout(() => el.remove(), 200);
    };
    el.querySelector('.toast-close').addEventListener('click', kill);
    root.appendChild(el);
    if (timeout) setTimeout(kill, timeout);
  }
  S.toast = toast;

  function setBtnBusy(btn, busy) {
    if (!btn) return;
    if (busy) {
      if (!btn.dataset.origHtml) btn.dataset.origHtml = btn.innerHTML;
      btn.classList.add('loading');
      btn.disabled = true;
      const use = btn.querySelector('svg.icon use');
      if (use) use.setAttribute('href', '/assets/icons.svg#i-loader-circle');
    } else {
      btn.classList.remove('loading');
      btn.disabled = false;
      if (btn.dataset.origHtml) {
        btn.innerHTML = btn.dataset.origHtml;
        delete btn.dataset.origHtml;
      }
    }
  }
  S.setBtnBusy = setBtnBusy;

  function showFormError(el, msg) {
    if (!el) return;
    let span = el.querySelector('span');
    if (!span) {
      span = document.createElement('span');
      el.appendChild(span);
    }
    span.textContent = msg || 'Something went wrong';
    el.classList.add('show');
  }
  S.showFormError = showFormError;

  let toastLibPromise = null;
  async function copyText(text, label = 'Copied to clipboard') {
    if (!text) return;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        toast(label, 'success', 2000);
        return;
      }
      throw new Error('clipboard unavailable');
    } catch (err) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.left = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        toast(label, 'success', 2000);
      } catch (e2) {
        toast('Could not copy automatically', 'error');
      }
    }
  }
  S.copyText = copyText;

  // -----------------------------------------------------------------------
  // Modal primitives
  // -----------------------------------------------------------------------

  function closeModal(silent = false) {
    if (state.logTimer) {
      clearInterval(state.logTimer);
      state.logTimer = null;
    }
    const root = $('#modal-root');
    const cb = modalOnClose;
    modalOnClose = null;
    if (root) root.innerHTML = '';
    if (!silent && cb) {
      try { cb(); } catch (err) { console.error(err); }
    }
  }

  function openModal({ title = '', subtitle = '', body = '', footer = '', size = '', onMount = null, onClose = null }) {
    closeModal();
    modalOnClose = onClose || null;
    const root = $('#modal-root');
    root.innerHTML = `<div class="modal-backdrop" data-backdrop>
      <div class="modal ${size}" role="dialog" aria-modal="true">
        <div class="modal-head">
          <div><div class="modal-title">${title}</div>${subtitle ? `<div class="modal-sub">${subtitle}</div>` : ''}</div>
          <button type="button" class="modal-x" data-close aria-label="Close">${icon('x')}</button>
        </div>
        ${body ? `<div class="modal-body">${body}</div>` : ''}
        ${footer ? `<div class="modal-foot">${footer}</div>` : ''}
      </div>
    </div>`;
    const el = root.firstElementChild;
    if (onMount) onMount(el);
    return el;
  }

  function openModalRaw(html, { onClose = null } = {}) {
    closeModal();
    modalOnClose = onClose || null;
    const root = $('#modal-root');
    root.innerHTML = html;
    return root.firstElementChild;
  }

  function confirmDialog(opts) {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        closeModal();
        resolve(value);
      };
      openModal({
        title: esc(opts.title || 'Are you sure?'),
        body: `<div style="font-size:13.4px;line-height:1.65;color:var(--text-2)">${opts.message || ''}${opts.detail ? `<div class="form-inline-note" style="margin:14px 0 0">${icon(opts.danger ? 'triangle-alert' : 'info')}<div>${opts.detail}</div></div>` : ''}</div>`,
        footer: `<button type="button" class="btn btn-secondary" data-confirm-cancel>${esc(opts.cancelLabel || 'Cancel')}</button><button type="button" class="btn ${opts.danger ? 'btn-danger' : 'btn-primary'}" data-confirm-ok>${esc(opts.confirmLabel || 'Confirm')}</button>`,
        onClose() { if (!settled) { settled = true; resolve(false); } },
        onMount(el) {
          el.querySelector('[data-confirm-cancel]').addEventListener('click', () => finish(false));
          el.querySelector('[data-confirm-ok]').addEventListener('click', () => finish(true));
          const okBtn = el.querySelector('[data-confirm-ok]');
          setTimeout(() => okBtn && okBtn.focus(), 30);
        },
      });
    });
  }
  S.confirmDialog = confirmDialog;

  // One-time global listeners for modal dismissal and copy buttons.
  document.addEventListener('click', (e) => {
    const t = e.target;
    if (t && t.matches && (t.matches('[data-backdrop]') || t.closest('[data-close]'))) {
      closeModal();
      return;
    }
    const cp = t && t.closest ? t.closest('[data-copy-target],[data-copy]') : null;
    if (cp) {
      e.preventDefault();
      let text = cp.dataset.copy || '';
      if (cp.dataset.copyTarget) {
        const target = $(cp.dataset.copyTarget);
        text = target ? target.textContent : '';
      }
      copyText(text);
    }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && $('#modal-root') && $('#modal-root').innerHTML) {
      closeModal();
    }
  });
  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key && e.key.toLowerCase() === 'k') {
      const root = $('#modal-root');
      if (!root) return;
      if (root.querySelector('.cmdk')) { e.preventDefault(); closeModal(true); return; }
      if (!view) return;
      e.preventDefault();
      openCommandPalette();
    }
  });

  // -----------------------------------------------------------------------
  // Secret + subsystem modals
  // -----------------------------------------------------------------------

  function showApiKeyModal(sub, key, opts = {}) {
    openModal({
      title: `${icon('key-round')} ${esc(opts.title || 'API key for ' + sub.name)}`,
      subtitle: esc(opts.subtitle || 'Copy this key now. It is shown only once; Stratos stores just a hash of it. You can rotate it at any time.'),
      body: `<div class="secret-box"><code id="secret-key-value">${esc(key)}</code><button type="button" class="btn btn-secondary btn-sm" data-copy-target="#secret-key-value">${icon('copy')}Copy</button></div>
        <div class="form-inline-note">${icon('info')}<div>Send it as <b>X-API-Key</b> (or <b>Authorization: Bearer …</b>) to any gateway route in this subsystem:<br><code style="font-family:var(--mono);font-size:11.5px;color:var(--text-2)">/gw/${esc(sub.id)}/&lt;service&gt;/</code></div></div>`,
      footer: `<button type="button" class="btn btn-primary" data-close>${esc(opts.buttonLabel || 'Done')}</button>`,
      onClose: opts.onDone || null,
    });
  }
  S.showApiKeyModal = showApiKeyModal;

  async function rotateApiKey(sub) {
    const ok = await confirmDialog({
      title: `Rotate API key for ${sub.name}?`,
      message: 'The current key stops working immediately. Any client or pipeline using it must be updated with the new key.',
      confirmLabel: 'Rotate key',
      danger: false,
    });
    if (!ok) return;
    try {
      const res = await api(`/subsystems/${sub.id}/rotate-key`, { method: 'POST' });
      toast('API key rotated', 'success');
      showApiKeyModal(res, res.api_key, { onDone: () => refreshCurrent() });
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function deleteSubsystem(sub) {
    const u = sub.usage || {};
    const force = (u.instances || 0) + (u.volumes || 0) + (u.services || 0) > 0;
    const detail = force
      ? `This permanently tears down <b>${u.instances || 0}</b> instance(s), <b>${u.volumes || 0}</b> volume(s), <b>${u.services || 0}</b> service(s), the isolated Docker network and the Windows workspace. This cannot be undone.`
      : 'This removes its isolated Docker network, Windows workspace and API key. This cannot be undone.';
    const ok = await confirmDialog({
      title: `Delete subsystem "${sub.name}"?`,
      message: `You are about to delete <code style="font-family:var(--mono);font-size:12px">${esc(sub.id)}</code> (${esc(sub.cidr)}).`,
      detail,
      confirmLabel: force ? 'Tear down subsystem' : 'Delete subsystem',
      danger: true,
    });
    if (!ok) return;
    try {
      await api(`/subsystems/${sub.id}${force ? '?force=true' : ''}`, { method: 'DELETE' });
      toast(`Subsystem "${sub.name}" deleted`, 'success');
      await refreshCurrent();
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function openSubsystemModal(existing = null, opts = {}) {
    const isEdit = !!existing;
    let selectedColor = existing && existing.color ? existing.color : COLOR_NAMES[Math.floor(Math.random() * COLOR_NAMES.length)];
    const colors = COLOR_NAMES.map((c) => `<button type="button" class="swatch-btn ${c === selectedColor ? 'active' : ''}" data-color="${c}" style="--c:${COLOR_HEX[c]}" title="${c}" aria-label="${c}"></button>`).join('');
    const body = `<form id="subsystem-form" autocomplete="off" novalidate>
      <div class="form-error" id="sub-error">${icon('triangle-alert')}<span></span></div>
      ${isEdit ? '' : `<div class="field"><label for="sub-name">Name <span class="opt">lowercase letters, numbers, hyphens</span></label><input class="input input-mono" id="sub-name" name="name" placeholder="e.g. production" maxlength="30" required spellcheck="false" /></div>`}
      <div class="field"><label for="sub-desc">Description <span class="opt">optional</span></label><input class="input" id="sub-desc" name="description" placeholder="What runs in this environment?" maxlength="280" value="${esc(existing ? existing.description : '')}" /></div>
      ${isEdit ? '' : `<div class="field"><label>Color</label><div class="swatches" id="sub-colors">${colors}</div></div>
      <div class="field"><label for="sub-cidr">Network CIDR <span class="opt">optional · IPv4</span></label><input class="input input-mono" id="sub-cidr" name="cidr" placeholder="Auto-assigned, e.g. 172.30.4.0/24" spellcheck="false" /><div class="hint">Stratos creates an isolated Docker bridge network on this block (prefix /16–/28). Leave empty to auto-pick the next free /24.</div></div>`}
      <div class="form-section-label">Resource quotas</div>
      <div class="form-grid cols-4">
        <div class="field"><label for="q-vcpu">vCPU</label><input class="input input-mono" id="q-vcpu" name="quota_vcpu" type="number" min="0.25" max="128" step="0.25" value="${existing ? existing.quota_vcpu : 4}" required /></div>
        <div class="field"><label for="q-mem">Memory MB</label><input class="input input-mono" id="q-mem" name="quota_memory_mb" type="number" min="128" max="262144" step="128" value="${existing ? existing.quota_memory_mb : 4096}" required /></div>
        <div class="field"><label for="q-inst">Instances</label><input class="input input-mono" id="q-inst" name="quota_instances" type="number" min="1" max="200" step="1" value="${existing ? existing.quota_instances : 10}" required /></div>
        <div class="field"><label for="q-vol">Volumes</label><input class="input input-mono" id="q-vol" name="quota_volumes" type="number" min="0" max="200" step="1" value="${existing ? existing.quota_volumes : 10}" required /></div>
      </div>
      <div class="hint">${isEdit ? 'Quotas cannot be lowered below current usage. Instance sizes including Windows processes count against vCPU and memory.' : 'Every subsystem gets a private Docker network, a Windows workspace folder, hard quotas, and its own gateway API key.'}</div>
      <div class="modal-foot" style="padding:18px 0 0;margin-top:4px">
        <button type="button" class="btn btn-secondary" data-close>Cancel</button>
        <button type="submit" class="btn btn-primary" id="sub-submit">${isEdit ? icon('save') + 'Save changes' : icon('plus') + 'Create subsystem'}</button>
      </div>
    </form>`;

    openModal({
      title: isEdit ? `Edit ${esc(existing.name)}` : 'New subsystem',
      subtitle: isEdit ? 'Adjust the description or resource quotas for this isolated environment.' : 'An AWS-style account: isolated network, quotas, workspace and API key.',
      body,
      onMount(el) {
        const form = el.querySelector('#subsystem-form');
        const errBox = el.querySelector('#sub-error');
        const submit = el.querySelector('#sub-submit');
        el.querySelectorAll('.swatch-btn').forEach((b) => b.addEventListener('click', () => {
          selectedColor = b.dataset.color;
          el.querySelectorAll('.swatch-btn').forEach((x) => x.classList.toggle('active', x === b));
        }));
        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          errBox.classList.remove('show');
          const fd = new FormData(form);
          const payload = {
            description: String(fd.get('description') || ''),
            quota_vcpu: Number(fd.get('quota_vcpu')),
            quota_memory_mb: Number(fd.get('quota_memory_mb')),
            quota_instances: Number(fd.get('quota_instances')),
            quota_volumes: Number(fd.get('quota_volumes')),
          };
          if (!isEdit) {
            payload.name = String(fd.get('name') || '').trim().toLowerCase();
            payload.color = selectedColor;
            const cidr = String(fd.get('cidr') || '').trim();
            if (cidr) payload.cidr = cidr;
            if (!payload.name) { showFormError(errBox, 'Give the subsystem a name.'); return; }
            if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(payload.name)) { showFormError(errBox, 'Name must be 2–30 lowercase letters, numbers or hyphens, and start/end with a letter or number.'); return; }
          }
          if (!Number.isFinite(payload.quota_vcpu) || payload.quota_vcpu < 0.25) { showFormError(errBox, 'vCPU quota must be at least 0.25.'); return; }
          if (!Number.isFinite(payload.quota_memory_mb) || payload.quota_memory_mb < 128) { showFormError(errBox, 'Memory quota must be at least 128 MB.'); return; }
          if (!Number.isFinite(payload.quota_instances) || payload.quota_instances < 1) { showFormError(errBox, 'Instance quota must be at least 1.'); return; }
          setBtnBusy(submit, true);
          try {
            const res = isEdit
              ? await api(`/subsystems/${existing.id}`, { method: 'PATCH', body: payload })
              : await api('/subsystems', { method: 'POST', body: payload });
            closeModal();
            if (!isEdit) toast(`Subsystem "${res.name}" created`, 'success');
            else toast(`Subsystem "${res.name}" updated`, 'success');
            if (opts.onDone) opts.onDone(res, { created: !isEdit });
            else if (!isEdit) showApiKeyModal(res, res.api_key, { onDone: () => refreshCurrent() });
            else refreshCurrent();
          } catch (err) {
            showFormError(errBox, err.message);
            setBtnBusy(submit, false);
          }
        });
        const nameInput = el.querySelector('#sub-name');
        if (nameInput) {
          nameInput.addEventListener('input', () => {
            const pos = nameInput.selectionStart;
            const clean = nameInput.value.toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9-]/g, '');
            if (clean !== nameInput.value) { nameInput.value = clean; try { nameInput.setSelectionRange(pos, pos); } catch (e) {} }
          });
          setTimeout(() => nameInput.focus(), 40);
        }
      },
    });
  }
  S.openSubsystemModal = openSubsystemModal;

  // -----------------------------------------------------------------------
  // Launch instance modal
  // -----------------------------------------------------------------------

  const LINUX_TPL = {
    nginx: { title: 'Nginx web server', sub: 'nginx:alpine · HTTP :80', image: 'nginx:alpine', command: '', port: '80', publish: true, icon: 'globe', defaultName: 'web' },
    python: { title: 'Python HTTP server', sub: 'python:3.12-alpine · HTTP :8000', image: 'python:3.12-alpine', command: 'python3 -m http.server 8000', port: '8000', publish: true, icon: 'file-code', defaultName: 'api' },
    alpine: { title: 'Alpine worker', sub: 'alpine:3.20 · long-running shell', image: 'alpine:3.20', command: 'while true; do sleep 3600; done', port: '', publish: false, icon: 'cpu', defaultName: 'worker' },
    custom: { title: 'Custom container', sub: 'Any image, command and port', image: '', command: '', port: '', publish: true, icon: 'box', defaultName: 'app' },
  };
  const WIN_TPL = {
    echo: { title: 'HTTP echo API', sub: 'Built-in PowerShell listener', publish: true, icon: 'globe', defaultName: 'win-api' },
    custom: { title: 'Custom PowerShell', sub: 'Your command, supervised', publish: true, icon: 'terminal', defaultName: 'win-task' },
  };
  const SIZES = [
    { name: 'Nano', cpu: 0.25, mem: 256 },
    { name: 'Micro', cpu: 0.5, mem: 512 },
    { name: 'Small', cpu: 1, mem: 1024 },
    { name: 'Medium', cpu: 2, mem: 2048 },
  ];

  async function openLaunchModal(preselectSid = null) {
    let subs, vols, secs;
    try {
      const [a, b, c] = await Promise.all([api('/subsystems'), api('/volumes'), api('/secrets')]);
      subs = a.subsystems || [];
      vols = b.volumes || [];
      secs = c.secrets || [];
      state.subsystems = subs;
      state.volumes = vols;
      state.secrets = secs;
      syncNav();
    } catch (err) {
      toast(err.message, 'error');
      return;
    }
    if (!subs.length) {
      toast('Create a subsystem before launching instances', 'info');
      openSubsystemModal(null, {
        onDone: async (res, meta) => {
          if (meta.created) showApiKeyModal(res, res.api_key, { onDone: () => openLaunchModal(res.id) });
          else openLaunchModal();
        },
      });
      return;
    }

    const ui = {
      os: 'linux',
      template: 'nginx',
      sizeIdx: 0,
      publish: true,
      subsystemId: (preselectSid && subs.some((s) => s.id === preselectSid)) ? preselectSid : subs[0].id,
      secretIds: new Set(),
    };
    let lastDefaultName = LINUX_TPL[ui.template].defaultName;

    const sizeCards = SIZES.map((s, i) => `<button type="button" class="size-card ${i === ui.sizeIdx ? 'active' : ''}" data-size="${i}"><div class="size-name">${s.name}</div><div class="size-val">${fmtCpu(s.cpu)} vCPU · ${s.mem} MB</div></button>`).join('');
    const subOptions = subs.map((s) => `<option value="${esc(s.id)}" ${s.id === ui.subsystemId ? 'selected' : ''}>${esc(s.name)} · ${esc(s.id)}</option>`).join('');

    const body = `<form id="launch-form" autocomplete="off" novalidate>
      <div class="form-error" id="lf-error">${icon('triangle-alert')}<span></span></div>
      <div class="form-section-label">Target</div>
      <div class="os-pick-grid" id="lf-os">
        <button type="button" class="os-pick active" data-os="linux"><span class="os-ico linux">${icon('terminal')}</span><span><div class="os-pick-title">Linux container</div><div class="os-pick-sub">Docker on the Linux node · CPU &amp; memory capped</div></span><span class="check-ico">${icon('circle-check')}</span></button>
        <button type="button" class="os-pick win" data-os="windows"><span class="os-ico windows">${icon('app-window')}</span><span><div class="os-pick-title">Windows process</div><div class="os-pick-sub">Supervised PowerShell process on Windows</div></span><span class="check-ico">${icon('circle-check')}</span></button>
      </div>
      <div class="form-grid">
        <div class="field"><label for="lf-sub">Subsystem</label><select class="input" id="lf-sub" name="subsystem_id">${subOptions}</select></div>
        <div class="field"><label for="lf-name">Instance name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="lf-name" name="name" maxlength="30" placeholder="web" spellcheck="false" /></div>
      </div>
      <div class="quota-preview" id="lf-quota" style="margin:-6px 0 14px"></div>
      <div class="form-section-label">Template</div>
      <div class="pick-grid" id="lf-picks"></div>
      <div id="lf-fields"></div>
      <div class="form-section-label">Size</div>
      <div class="size-grid" id="lf-sizes">${sizeCards}</div>
      <div class="form-section-label">Networking &amp; service</div>
      <label class="check-row" id="lf-publish-row"><input type="checkbox" id="lf-publish" checked /><span><span class="cr-main">Publish service through the gateway</span><span class="cr-sub">Creates an HTTP route at <code class="mono" id="lf-gw-hint">/gw/…</code> and probes it from both nodes.</span></span></label>
      <div class="field" id="lf-port-wrap"><label for="lf-port" id="lf-port-label">Container port</label><input class="input input-mono" id="lf-port" name="port" type="number" min="1" max="65535" placeholder="e.g. 80" /><div class="hint" id="lf-port-hint"></div></div>
      <div id="lf-volume-wrap">
        <div class="field"><label for="lf-volume">Volume <span class="opt">optional</span></label><select class="input" id="lf-volume"></select></div>
        <div class="field" id="lf-mount-wrap" style="display:none"><label for="lf-mount">Mount path inside container</label><input class="input input-mono" id="lf-mount" value="/data" /></div>
        <div class="hint" id="lf-winvol-hint" style="display:none;margin:-6px 0 12px">The Windows process starts in the volume folder and receives its path in <span class="mono">$env:STRATOS_VOLUME_PATH</span>.</div>
      </div>
      <div class="field"><label>Secrets <span class="opt">encrypted · injected as env vars · optional</span></label><div class="secret-pick-list" id="lf-secrets"></div><div class="hint">Selected secrets are decrypted in memory only at launch. Rotating a secret affects future launches and restarts, not already-running workloads.</div></div>
      <div class="field"><label for="lf-env">Environment variables <span class="opt">optional · one KEY=value per line</span></label><textarea class="input input-mono" id="lf-env" rows="2" spellcheck="false" placeholder="APP_ENV=production&#10;PORT=8080"></textarea></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px">
        <button type="button" class="btn btn-secondary" data-close>Cancel</button>
        <button type="submit" class="btn btn-primary" id="lf-submit">${icon('play')}Launch instance</button>
      </div>
    </form>`;

    openModal({
      title: 'Launch instance',
      subtitle: 'Provision a Linux container or a supervised Windows process inside a subsystem.',
      body,
      size: 'wide',
      onMount(el) {
        const form = el.querySelector('#launch-form');
        const errBox = el.querySelector('#lf-error');
        const nameInput = el.querySelector('#lf-name');
        const subSel = el.querySelector('#lf-sub');
        const publishCb = el.querySelector('#lf-publish');
        const portInput = el.querySelector('#lf-port');
        const portWrap = el.querySelector('#lf-port-wrap');
        const portLabel = el.querySelector('#lf-port-label');
        const portHint = el.querySelector('#lf-port-hint');
        const volWrap = el.querySelector('#lf-volume-wrap');
        const volSel = el.querySelector('#lf-volume');
        const mountWrap = el.querySelector('#lf-mount-wrap');
        const mountInput = el.querySelector('#lf-mount');
        const winVolHint = el.querySelector('#lf-winvol-hint');
        const secretsEl = el.querySelector('#lf-secrets');
        const picksEl = el.querySelector('#lf-picks');
        const fieldsEl = el.querySelector('#lf-fields');
        const quotaEl = el.querySelector('#lf-quota');
        const gwHint = el.querySelector('#lf-gw-hint');
        const submit = el.querySelector('#lf-submit');

        const tplMap = () => (ui.os === 'linux' ? LINUX_TPL : WIN_TPL);
        const curTpl = () => tplMap()[ui.template];

        function renderPicks() {
          const map = tplMap();
          picksEl.innerHTML = Object.entries(map).map(([key, t]) => `<button type="button" class="pick ${key === ui.template ? 'active' : ''}" data-template="${key}"><span class="pick-title">${icon(t.icon)}${esc(t.title)}</span><span class="pick-sub">${esc(t.sub)}</span></button>`).join('');
        }

        function renderFields() {
          if (ui.os === 'linux' && ui.template === 'custom') {
            fieldsEl.innerHTML = `<div class="form-grid" style="margin-top:12px"><div class="field" style="margin-bottom:8px"><label for="lf-image">Container image</label><input class="input input-mono" id="lf-image" placeholder="e.g. ghcr.io/org/app:latest" spellcheck="false" /></div><div class="field" style="margin-bottom:8px"><label for="lf-cmd">Command <span class="opt">optional · run with sh -c</span></label><input class="input input-mono" id="lf-cmd" placeholder="e.g. node server.js" spellcheck="false" /></div></div>`;
          } else if (ui.os === 'windows' && ui.template === 'custom') {
            fieldsEl.innerHTML = `<div class="field" style="margin-top:12px"><label for="lf-wcmd">PowerShell command</label><textarea class="input input-mono" id="lf-wcmd" rows="4" spellcheck="false" placeholder="Write-Output 'hello from Windows'&#10;Start-Sleep -Seconds 3600"></textarea><div class="hint">Runs as a hidden, supervised process. Output is captured to stdout.log / stderr.log; use <b>Logs</b> to read it.</div></div>`;
          } else {
            fieldsEl.innerHTML = '';
          }
        }

        function renderSecrets() {
          const list = (secs || []).filter((s) => s.subsystem_id === ui.subsystemId);
          Array.from(ui.secretIds).forEach((id) => { if (!list.some((s) => s.id === id)) ui.secretIds.delete(id); });
          if (!list.length) {
            secretsEl.innerHTML = `<div class="dim" style="font-size:12.2px;line-height:1.5">No secrets in this subsystem yet. Create them on the <a class="link" href="#/secrets" data-close>Secrets</a> page, then launch again.</div>`;
            return;
          }
          secretsEl.innerHTML = list.map((s) => `<label class="secret-chip ${ui.secretIds.has(s.id) ? 'active' : ''}" title="${esc(s.description || s.name)}"><input type="checkbox" data-secret-id="${esc(s.id)}" ${ui.secretIds.has(s.id) ? 'checked' : ''}/><span class="mono">${esc(s.name)}</span>${s.description ? `<span class="sc-desc">${esc(truncate(s.description, 24))}</span>` : ''}</label>`).join('');
        }
        secretsEl.addEventListener('change', (e) => {
          const cb = e.target.closest('[data-secret-id]');
          if (!cb) return;
          if (cb.checked) ui.secretIds.add(cb.dataset.secretId); else ui.secretIds.delete(cb.dataset.secretId);
          cb.closest('.secret-chip').classList.toggle('active', cb.checked);
        });

        function renderVolumes() {
          const isWin = ui.os === 'windows';
          volWrap.style.display = '';
          const allowed = isWin ? ['windows', 'shared'] : ['linux', 'shared'];
          const list = (state.volumes || []).filter((v) => v.subsystem_id === ui.subsystemId && allowed.includes(v.node));
          const noneLabel = isWin ? 'None — no attached volume' : 'None — ephemeral container filesystem';
          volSel.innerHTML = `<option value="">${noneLabel}</option>` + list.map((v) => `<option value="${esc(v.id)}">${esc(v.name)} · ${esc(v.id)}${v.driver === 'drive' ? ' · shared drive' : ''}${v.attached_to ? ' · attached to ' + esc(v.attached_to.name) : ' · available'}</option>`).join('');
          volSel.disabled = !list.length;
          if (!isWin) {
            mountWrap.style.display = volSel.value ? '' : 'none';
            if (winVolHint) winVolHint.style.display = 'none';
          } else {
            mountWrap.style.display = 'none';
            if (winVolHint) winVolHint.style.display = volSel.value ? '' : 'none';
          }
        }

        function quotaCheck() {
          const sub = subs.find((s) => s.id === ui.subsystemId);
          const usage = sub.usage || { vcpu: 0, memory_mb: 0, instances: 0 };
          const size = SIZES[ui.sizeIdx];
          const items = [
            { label: 'vCPU', text: `${fmtCpu(usage.vcpu + size.cpu)} / ${fmtCpu(sub.quota_vcpu)}`, over: usage.vcpu + size.cpu > sub.quota_vcpu + 1e-9 },
            { label: 'Memory', text: `${fmtNum(usage.memory_mb + size.mem)} / ${fmtNum(sub.quota_memory_mb)} MB`, over: usage.memory_mb + size.mem > sub.quota_memory_mb },
            { label: 'Instances', text: `${usage.instances + 1} / ${sub.quota_instances}`, over: usage.instances + 1 > sub.quota_instances },
          ];
          quotaEl.innerHTML = items.map((x) => `<span class="quota-pill ${x.over ? 'over' : ''}" title="${x.over ? 'Exceeds subsystem quota' : 'Within quota'}">${x.label} ${x.text}${x.over ? ' · over quota' : ''}</span>`).join('');
          return items.every((x) => !x.over);
        }

        function sync() {
          const t = curTpl();
          const isWin = ui.os === 'windows';
          el.querySelectorAll('#lf-os .os-pick').forEach((b) => b.classList.toggle('active', b.dataset.os === ui.os));
          el.querySelectorAll('#lf-picks .pick').forEach((b) => b.classList.toggle('active', b.dataset.template === ui.template));
          el.querySelectorAll('#lf-sizes .size-card').forEach((b) => b.classList.toggle('active', Number(b.dataset.size) === ui.sizeIdx));
          publishCb.checked = ui.publish;
          gwHint.textContent = ui.publish ? `/gw/${ui.subsystemId}/${nameInput.value.trim() || '<name>'}/` : 'not published';
          // Publish toggle is available for all templates; alpine/custom default off.
          const portNeeded = isWin ? (ui.template === 'echo' || ui.publish) : ui.publish;
          portWrap.style.display = portNeeded ? '' : 'none';
          portLabel.textContent = isWin ? 'Listen port' : 'Container port';
          if (isWin) {
            portHint.textContent = ui.template === 'echo'
              ? 'Leave empty to auto-assign a free port on the Windows host. Windows processes listen directly on this port.'
              : (ui.publish ? 'Your command must listen on this port. Stratos routes the gateway here.' : 'Optional. Port the command should listen on (not published).');
          } else {
            portHint.textContent = 'Published on 127.0.0.1 of the Linux node and reachable from Windows via localhost. The gateway only proxies HTTP.';
          }
          quotaCheck();
        }

        function applyTemplate(key) {
          ui.template = key;
          const t = tplMap()[key];
          ui.publish = !!t.publish;
          portInput.value = t.port || '';
          portInput.placeholder = (ui.os === 'windows' && key === 'echo') ? 'Auto (recommended)' : (key === 'custom' && ui.os === 'linux' ? 'e.g. 8080' : 'Port');
          renderPicks();
          renderFields();
          const defName = t.defaultName;
          if (!nameInput.value.trim() || nameInput.value.trim() === lastDefaultName) {
            nameInput.value = defName;
            lastDefaultName = defName;
          }
          sync();
        }

        // Initial template
        nameInput.value = LINUX_TPL[ui.template].defaultName;
        portInput.value = LINUX_TPL[ui.template].port;
        renderPicks();
        renderFields();
        renderVolumes();
        renderSecrets();
        sync();

        el.querySelector('#lf-os').addEventListener('click', (e) => {
          const b = e.target.closest('[data-os]');
          if (!b || b.dataset.os === ui.os) return;
          ui.os = b.dataset.os;
          applyTemplate(ui.os === 'linux' ? 'nginx' : 'echo');
          renderVolumes();
          renderSecrets();
          sync();
        });
        picksEl.addEventListener('click', (e) => {
          const b = e.target.closest('[data-template]');
          if (!b) return;
          applyTemplate(b.dataset.template);
        });
        el.querySelector('#lf-sizes').addEventListener('click', (e) => {
          const b = e.target.closest('[data-size]');
          if (!b) return;
          ui.sizeIdx = Number(b.dataset.size);
          sync();
        });
        subSel.addEventListener('change', () => {
          ui.subsystemId = subSel.value;
          renderVolumes();
          renderSecrets();
          sync();
        });
        publishCb.addEventListener('change', () => {
          ui.publish = publishCb.checked;
          sync();
        });
        volSel.addEventListener('change', () => {
          if (ui.os === 'windows') {
            mountWrap.style.display = 'none';
            if (winVolHint) winVolHint.style.display = volSel.value ? '' : 'none';
          } else {
            mountWrap.style.display = volSel.value ? '' : 'none';
          }
        });
        nameInput.addEventListener('input', () => {
          const clean = nameInput.value.toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9-]/g, '');
          if (clean !== nameInput.value) nameInput.value = clean;
          gwHint.textContent = ui.publish ? `/gw/${ui.subsystemId}/${nameInput.value.trim() || '<name>'}/` : 'not published';
        });

        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          errBox.classList.remove('show');
          const name = nameInput.value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(name)) {
            showFormError(errBox, 'Instance name must be 2–30 lowercase letters, numbers or hyphens, starting and ending with a letter or number.');
            return;
          }
          if (!quotaCheck()) {
            showFormError(errBox, 'This launch would exceed the subsystem quota. Pick a smaller size or raise the quota.');
            return;
          }
          const size = SIZES[ui.sizeIdx];
          let env;
          try { env = parseEnvText(el.querySelector('#lf-env').value); }
          catch (err) { showFormError(errBox, err.message); return; }
          const payload = {
            subsystem_id: ui.subsystemId, name, node: ui.os, cpu: size.cpu, memory_mb: size.mem,
            env, publish_service: !!ui.publish,
          };
          if (ui.secretIds.size) payload.secret_ids = Array.from(ui.secretIds);
          const portVal = portInput.value.trim();
          if (ui.os === 'linux') {
            if (ui.template === 'custom') {
              const image = el.querySelector('#lf-image').value.trim();
              const cmd = el.querySelector('#lf-cmd').value.trim();
              if (!image) { showFormError(errBox, 'Enter a container image (for example nginx:alpine).'); return; }
              payload.image = image; payload.command = cmd; payload.template = 'custom';
            } else {
              const t = LINUX_TPL[ui.template];
              payload.image = t.image; payload.command = t.command || ''; payload.template = ui.template;
            }
            if (ui.publish) {
              const p = Number(portVal);
              if (!Number.isInteger(p) || p < 1 || p > 65535) { showFormError(errBox, 'Enter the container port to publish (1–65535).'); return; }
              payload.port = p;
            }
            if (volSel.value) {
              payload.volume_id = volSel.value;
              payload.mount_path = mountInput.value.trim() || '/data';
              if (!payload.mount_path.startsWith('/')) { showFormError(errBox, 'Mount path must be absolute (start with /).'); return; }
            }
          } else {
            payload.template = ui.template;
            if (volSel.value) payload.volume_id = volSel.value;
            if (ui.template === 'custom') {
              const cmd = el.querySelector('#lf-wcmd').value.trim();
              if (!cmd) { showFormError(errBox, 'Enter the PowerShell command to run.'); return; }
              payload.command = cmd;
            }
            if (portVal) {
              const p = Number(portVal);
              if (!Number.isInteger(p) || p < 1 || p > 65535) { showFormError(errBox, 'Listen port must be between 1 and 65535.'); return; }
              payload.port = p;
            } else if (ui.template === 'custom' && ui.publish) {
              showFormError(errBox, 'Enter the listen port for your PowerShell command.');
              return;
            }
          }
          setBtnBusy(submit, true);
          try {
            const res = await api('/instances', { method: 'POST', body: payload });
            closeModal();
            toast(`Instance "${res.name}" launched on ${OS_META[res.node].label}${res.host_port ? ' · port ' + res.host_port : ''}`, 'success');
            await refreshCurrent();
          } catch (err) {
            showFormError(errBox, err.message);
            setBtnBusy(submit, false);
          }
        });
        setTimeout(() => nameInput.focus(), 40);
      },
    });
  }
  S.openLaunchModal = openLaunchModal;

  // -----------------------------------------------------------------------
  // Register service modal
  // -----------------------------------------------------------------------

  async function openRegisterServiceModal() {
    let insts, svcs;
    try {
      const [a, b] = await Promise.all([api('/instances'), api('/services')]);
      insts = a.instances || [];
      svcs = b.services || [];
      state.instances = insts;
      state.services = svcs;
    } catch (err) { toast(err.message, 'error'); return; }
    const eligible = insts.filter((i) => i.host_port && !i.service_id);
    if (!eligible.length) {
      openModal({
        title: 'Register a service',
        body: `<div style="font-size:13.3px;line-height:1.65;color:var(--text-2)">Every instance that has a published port already has a gateway service, or no instance has a published port yet.<br><br>Launch an instance with <b>“Publish service through the gateway”</b> enabled, and Stratos registers it automatically. You can also relaunch with a port to get a route.</div>`,
        footer: `<button type="button" class="btn btn-primary" data-close>Got it</button>`,
      });
      return;
    }
    const options = eligible.map((i, idx) => `<option value="${esc(i.id)}">${esc(i.subsystem_name)} / ${esc(i.name)} · ${OS_META[i.node].label} :${i.host_port}</option>`).join('');
    const body = `<form id="reg-form" autocomplete="off" novalidate>
      <div class="form-error" id="reg-error">${icon('triangle-alert')}<span></span></div>
      <div class="field"><label for="reg-inst">Exposed instance</label><select class="input" id="reg-inst">${options}</select><div class="hint">Only instances with a published port and no existing service are listed.</div></div>
      <div class="field"><label for="reg-name">Service name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="reg-name" maxlength="30" spellcheck="false" /></div>
      <div class="form-inline-note">${icon('link-2')}<div id="reg-preview"></div></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="reg-submit">${icon('plus')}Register service</button></div>
    </form>`;
    openModal({
      title: 'Register service',
      subtitle: 'Publish an exposed instance through the unified Stratos gateway.',
      body,
      onMount(el) {
        const form = el.querySelector('#reg-form');
        const sel = el.querySelector('#reg-inst');
        const nameInput = el.querySelector('#reg-name');
        const preview = el.querySelector('#reg-preview');
        const errBox = el.querySelector('#reg-error');
        const submit = el.querySelector('#reg-submit');
        const sync = () => {
          const inst = eligible.find((i) => i.id === sel.value) || eligible[0];
          nameInput.value = nameInput.dataset.touched === '1' ? nameInput.value : inst.name;
          preview.innerHTML = `Gateway route: <b style="font-family:var(--mono);font-size:11.5px">${esc(location.origin)}/gw/${esc(inst.subsystem_id)}/${esc(nameInput.value || '<name>')}/</b><br><span style="color:var(--text-3)">Upstream: ${esc(OS_META[inst.node].label)} ${inst.node === 'windows' ? 'process' : 'container'} on port ${inst.host_port} · ${inst.node === 'windows' ? 'reached via the Windows host address' : '127.0.0.1 on Linux'}</span>`;
        };
        sel.addEventListener('change', sync);
        nameInput.addEventListener('input', () => {
          nameInput.dataset.touched = '1';
          nameInput.value = nameInput.value.toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9-]/g, '');
          sync();
        });
        sync();
        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          errBox.classList.remove('show');
          const inst = eligible.find((i) => i.id === sel.value) || eligible[0];
          const name = nameInput.value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(name)) { showFormError(errBox, 'Service name must be 2–30 lowercase letters, numbers or hyphens.'); return; }
          setBtnBusy(submit, true);
          try {
            await api('/services', { method: 'POST', body: { subsystem_id: inst.subsystem_id, instance_id: inst.id, name } });
            closeModal();
            toast(`Service "${name}" registered`, 'success');
            await refreshCurrent();
          } catch (err) {
            showFormError(errBox, err.message);
            setBtnBusy(submit, false);
          }
        });
        setTimeout(() => { nameInput.focus(); nameInput.select(); }, 40);
      },
    });
  }
  S.openRegisterServiceModal = openRegisterServiceModal;

  // -----------------------------------------------------------------------
  // Logs modal
  // -----------------------------------------------------------------------

  function openLogsModal(inst) {
    const nodeLabel = OS_META[inst.node] ? OS_META[inst.node].label : inst.node;
    openModal({
      title: `${icon('file-text')} Logs · ${esc(inst.name)}`,
      subtitle: `${nodeLabel} ${inst.node === 'linux' ? 'container stdout + stderr' : 'process stdout + stderr'} · last 300 lines`,
      size: 'wide',
      body: `<div class="log-toolbar"><span class="live-dot"><span class="dot green pulse"></span>Auto-refreshing every 2.5s</span><span class="mono">${esc(inst.id)}</span></div><pre class="log-pre" id="log-pre">Loading logs…</pre>`,
      footer: `<button type="button" class="btn btn-secondary" data-log-refresh>${icon('refresh-cw')}Refresh now</button><button type="button" class="btn btn-primary" data-close>Close</button>`,
      onClose() {
        if (state.logTimer) { clearInterval(state.logTimer); state.logTimer = null; }
      },
      onMount(el) {
        let first = true;
        const load = async (announce = false) => {
          const pre = el.querySelector('#log-pre');
          if (!pre) return;
          try {
            const res = await api(`/instances/${inst.id}/logs?tail=300`);
            const stick = first || (pre.scrollHeight - pre.scrollTop - pre.clientHeight < 70);
            pre.textContent = res.logs || '(no output yet)';
            if (stick) pre.scrollTop = pre.scrollHeight;
            first = false;
            if (announce) toast('Logs refreshed', 'info', 1700);
          } catch (err) {
            if (pre.textContent === 'Loading logs…' || first) pre.textContent = `Could not load logs: ${err.message}`;
          }
        };
        el.querySelector('[data-log-refresh]').addEventListener('click', () => load(true));
        load();
        if (state.logTimer) clearInterval(state.logTimer);
        state.logTimer = setInterval(() => load(false), 2500);
      },
    });
  }
  S.openLogsModal = openLogsModal;

  // -----------------------------------------------------------------------
  // Change password modal
  // -----------------------------------------------------------------------

  function openChangePasswordModal() {
    const body = `<form id="pw-form" autocomplete="off" novalidate>
      <div class="form-error" id="pw-error">${icon('triangle-alert')}<span></span></div>
      <div class="field"><label for="pw-current">Current password</label><input class="input" id="pw-current" type="password" autocomplete="current-password" required /></div>
      <div class="field"><label for="pw-new">New password <span class="opt">at least 8 characters</span></label><input class="input" id="pw-new" type="password" autocomplete="new-password" required /></div>
      <div class="field"><label for="pw-confirm">Confirm new password</label><input class="input" id="pw-confirm" type="password" autocomplete="new-password" required /></div>
      <div class="hint">Changing the password signs out every other active session.</div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="pw-submit">${icon('lock')}Update password</button></div>
    </form>`;
    openModal({
      title: 'Change password',
      subtitle: `Signed in as ${esc(state.user ? state.user.username : 'admin')}.`,
      body,
      onMount(el) {
        const form = el.querySelector('#pw-form');
        const errBox = el.querySelector('#pw-error');
        const submit = el.querySelector('#pw-submit');
        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          errBox.classList.remove('show');
          const cur = el.querySelector('#pw-current').value;
          const nw = el.querySelector('#pw-new').value;
          const cf = el.querySelector('#pw-confirm').value;
          if (nw.length < 8) { showFormError(errBox, 'New password must be at least 8 characters.'); return; }
          if (nw !== cf) { showFormError(errBox, 'The new passwords do not match.'); return; }
          setBtnBusy(submit, true);
          try {
            await api('/auth/change-password', { method: 'POST', body: { current_password: cur, new_password: nw } });
            closeModal();
            toast('Password updated. Other sessions were signed out.', 'success');
          } catch (err) {
            showFormError(errBox, err.message);
            setBtnBusy(submit, false);
          }
        });
        setTimeout(() => el.querySelector('#pw-current').focus(), 40);
      },
    });
  }
  S.openChangePasswordModal = openChangePasswordModal;

  // -----------------------------------------------------------------------
  // Command palette
  // -----------------------------------------------------------------------

  S.go = (route) => {
    const h = '#/' + route;
    if (location.hash === h) { if (view) navigate(); }
    else location.hash = h;
  };

  function paletteItems() {
    return [
      { group: 'Navigate', label: 'Overview', icon: 'layout-dashboard', run: () => S.go('overview') },
      { group: 'Navigate', label: 'Blueprints & deployments', icon: 'blocks', run: () => S.go('blueprints') },
      { group: 'Navigate', label: 'Git builds & pipelines', icon: 'workflow', run: () => S.go('builds') },
      { group: 'Navigate', label: 'Subsystems', icon: 'layers', run: () => S.go('subsystems') },
      { group: 'Navigate', label: 'Instances', icon: 'box', run: () => S.go('instances') },
      { group: 'Navigate', label: 'Services & gateway', icon: 'globe', run: () => S.go('services') },
      { group: 'Navigate', label: 'Discovery & Create', icon: 'search', hint: 'Scan this OS and launch what it has', run: () => S.go('discovery') },
      { group: 'Navigate', label: 'Storage volumes', icon: 'hard-drive', run: () => S.go('storage') },
      { group: 'Navigate', label: 'AI models (Colibri)', icon: 'cpu', hint: 'Local LLM runtime, catalog & downloads', run: () => S.go('ai') },
      { group: 'Navigate', label: 'Health checks & alerts', icon: 'shield-check', run: () => S.go('health') },
      { group: 'Navigate', label: 'Scheduler & backups', icon: 'clock', run: () => S.go('scheduler') },
      { group: 'Navigate', label: 'Secrets vault', icon: 'key-round', run: () => S.go('secrets') },
      { group: 'Navigate', label: 'Access, SSO & remote', icon: 'lock', run: () => S.go('access') },
      { group: 'Navigate', label: 'Logs search', icon: 'file-text', run: () => S.go('logs') },
      { group: 'Navigate', label: 'Linux node', icon: 'terminal', run: () => S.go('node/linux') },
      { group: 'Navigate', label: 'Windows node', icon: 'app-window', run: () => S.go('node/windows') },
      { group: 'Navigate', label: 'Terminal', icon: 'command', run: () => S.go('terminal') },
      { group: 'Navigate', label: 'Files', icon: 'folder', run: () => S.go('files') },
      { group: 'Navigate', label: 'Activity log', icon: 'activity', run: () => S.go('activity') },
      { group: 'Actions', label: 'Launch instance', icon: 'plus', hint: 'Linux or Windows', run: () => openLaunchModal() },
      { group: 'Actions', label: 'Create subsystem', icon: 'layers', hint: 'Isolated network + quota', run: () => openSubsystemModal(null) },
      { group: 'Actions', label: 'Register service', icon: 'link-2', run: () => openRegisterServiceModal() },
      { group: 'Actions', label: 'Open Linux root shell', icon: 'shield-check', hint: 'unrestricted', run: () => { state.terminalPref = { node: 'linux', root: true }; S.go('terminal'); } },
      { group: 'Actions', label: 'Open Windows PowerShell', icon: 'app-window', run: () => { state.terminalPref = { node: 'windows', root: false }; S.go('terminal'); } },
      { group: 'Actions', label: 'Change password', icon: 'key-round', run: () => openChangePasswordModal() },
      { group: 'Actions', label: 'Sign out', icon: 'log-out', run: () => logout() },
    ];
  }

  function openCommandPalette() {
    closeModal(true);
    const items = paletteItems();
    let filtered = items.slice();
    let selected = 0;
    const listEl = () => $('#cmdk-list');

    const render = () => {
      const list = listEl();
      if (!list) return;
      if (!filtered.length) {
        list.innerHTML = `<div class="cmdk-empty">No matching pages or actions.</div>`;
        return;
      }
      if (selected >= filtered.length) selected = 0;
      if (selected < 0) selected = filtered.length - 1;
      let html = '';
      let lastGroup = '';
      filtered.forEach((it, idx) => {
        if (it.group !== lastGroup) {
          html += `<div class="cmdk-group">${esc(it.group)}</div>`;
          lastGroup = it.group;
        }
        html += `<button type="button" class="cmdk-item ${idx === selected ? 'selected' : ''}" data-idx="${idx}">${icon(it.icon)}<span>${esc(it.label)}</span>${it.hint ? `<span class="hint-key">${esc(it.hint)}</span>` : ''}</button>`;
      });
      list.innerHTML = html;
      const sel = list.querySelector('.cmdk-item.selected');
      if (sel) sel.scrollIntoView({ block: 'nearest' });
    };

    const runItem = (it) => {
      if (!it) return;
      closeModal(true);
      setTimeout(() => { try { it.run(); } catch (err) { toast(err.message, 'error'); } }, 10);
    };

    openModalRaw(`<div class="modal-backdrop" data-backdrop>
      <div class="modal cmdk" role="dialog" aria-modal="true">
        <div class="cmdk-input-wrap">${icon('search')}<input id="cmdk-input" placeholder="Search pages and actions…" autocomplete="off" spellcheck="false" /><span class="kbd">ESC</span></div>
        <div class="cmdk-list" id="cmdk-list"></div>
        <div class="cmdk-foot"><span><span class="kbd">↑</span><span class="kbd">↓</span> navigate</span><span><span class="kbd">↵</span> select</span><span style="margin-left:auto">Stratos command bar</span></div>
      </div>
    </div>`, { onClose: null });

    const input = $('#cmdk-input');
    render();
    input.addEventListener('input', () => {
      const q = input.value.trim().toLowerCase();
      filtered = items.filter((it) => !q || it.label.toLowerCase().includes(q) || it.group.toLowerCase().includes(q));
      selected = 0;
      render();
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); selected += 1; render(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); selected -= 1; render(); }
      else if (e.key === 'Enter') { e.preventDefault(); runItem(filtered[selected]); }
    });
    $('#cmdk-list').addEventListener('click', (e) => {
      const b = e.target.closest('.cmdk-item');
      if (b) runItem(filtered[Number(b.dataset.idx)]);
    });
    setTimeout(() => input.focus(), 30);
  }
  S.openCommandPalette = openCommandPalette;

  // -----------------------------------------------------------------------
  // Shell + navigation
  // -----------------------------------------------------------------------

  function shellHTML() {
    const user = state.user ? state.user.username : 'admin';
    const initial = (user || 'A').slice(0, 1).toUpperCase();
    return `<div class="app-shell">
      <aside class="sidebar" id="sidebar">
        <div class="brand">
          <div class="brand-mark">${icon('cloud-cog')}</div>
          <div><div class="brand-name">STRATOS</div><div class="brand-tag">CONTROL PLANE</div></div>
        </div>
        <div class="workspace">
          <div class="workspace-icon">${icon('blocks')}</div>
          <div><div class="workspace-name">Local Cloud</div><div class="workspace-sub"><span class="dot green pulse"></span>Cross-OS fabric</div></div>
          <span class="chev">${icon('chevron-down')}</span>
        </div>
        <nav class="nav" aria-label="Primary">
          <div class="nav-label">Overview</div>
          <a class="nav-item" data-route="overview" href="#/overview">${icon('layout-dashboard')}<span>Mission control</span></a>
          <div class="nav-label">Cloud</div>
          <a class="nav-item" data-route="blueprints" href="#/blueprints">${icon('blocks')}<span>Blueprints</span></a>
          <a class="nav-item" data-route="builds" href="#/builds">${icon('workflow')}<span>Builds</span></a>
          <a class="nav-item" data-route="subsystems" href="#/subsystems">${icon('layers')}<span>Subsystems</span><span class="nav-count" id="nav-count-subsystems">0</span></a>
          <a class="nav-item" data-route="instances" href="#/instances">${icon('box')}<span>Instances</span><span class="nav-count" id="nav-count-instances">0</span></a>
          <a class="nav-item" data-route="services" href="#/services">${icon('globe')}<span>Services</span><span class="nav-count" id="nav-count-services">0</span></a>
          <a class="nav-item" data-route="discovery" href="#/discovery">${icon('search')}<span>Discovery &amp; Create</span></a>
          <a class="nav-item" data-route="storage" href="#/storage">${icon('hard-drive')}<span>Storage</span></a>
          <div class="nav-label">AI</div>
          <a class="nav-item" data-route="ai" href="#/ai">${icon('cpu')}<span>AI models</span><span class="nav-dot" id="nav-dot-ai"></span></a>
          <div class="nav-label">Operations</div>
          <a class="nav-item" data-route="health" href="#/health">${icon('shield-check')}<span>Health &amp; alerts</span></a>
          <a class="nav-item" data-route="scheduler" href="#/scheduler">${icon('clock')}<span>Scheduler &amp; backups</span></a>
          <a class="nav-item" data-route="secrets" href="#/secrets">${icon('key-round')}<span>Secrets</span></a>
          <a class="nav-item" data-route="access" href="#/access">${icon('lock')}<span>Access &amp; SSO</span></a>
          <div class="nav-label">Infrastructure</div>
          <a class="nav-item" data-route="node/linux" href="#/node/linux">${icon('terminal')}<span>Linux node</span><span class="nav-dot" id="nav-dot-linux"></span></a>
          <a class="nav-item" data-route="node/windows" href="#/node/windows">${icon('app-window')}<span>Windows node</span><span class="nav-dot" id="nav-dot-windows"></span></a>
          <a class="nav-item" data-route="terminal" href="#/terminal">${icon('command')}<span>Terminal</span></a>
          <a class="nav-item" data-route="files" href="#/files">${icon('folder')}<span>Files</span></a>
          <div class="nav-label">Observe</div>
          <a class="nav-item" data-route="logs" href="#/logs">${icon('file-text')}<span>Logs</span></a>
          <a class="nav-item" data-route="activity" href="#/activity">${icon('activity')}<span>Activity</span></a>
        </nav>
        <div class="sidebar-foot">
          <div class="gateway-card">
            <div class="gateway-card-top"><span class="dot green pulse"></span>Gateway <span style="margin-left:auto;font-family:var(--mono);font-size:9.5px;color:var(--text-3);letter-spacing:.08em">LIVE</span></div>
            <div class="gateway-card-sub">One HTTP entry point for Linux &amp; Windows services at <code>/gw/&lt;subsystem&gt;/&lt;service&gt;/</code></div>
          </div>
          <div class="version-row"><span>Stratos v1.2.0</span><span>Local cloud</span></div>
        </div>
      </aside>
      <div class="sidebar-backdrop" id="sidebar-backdrop"></div>
      <div class="main">
        <header class="topbar">
          <div class="topbar-left">
            <button type="button" class="btn btn-ghost btn-icon mobile-menu" id="mobile-menu-btn" aria-label="Open navigation">${icon('panel-left')}</button>
            <div class="breadcrumb"><span class="parent">Local Cloud</span>${icon('chevron-right')}<b id="crumb-page">Overview</b></div>
          </div>
          <div class="topbar-right">
            <button type="button" class="btn btn-ghost btn-icon" id="refresh-btn" title="Refresh current view" aria-label="Refresh">${icon('refresh-cw')}</button>
            <button type="button" class="cmdk-btn" id="cmdk-btn" title="Command palette">${icon('command')}<span class="cmdk-label">Jump to…</span><span class="kbd">⌘K</span></button>
            <span class="top-clock" id="top-clock"></span>
            <div class="menu-wrap">
              <button type="button" class="avatar-btn" id="user-menu-btn" aria-label="Account menu"><span class="avatar">${esc(initial)}</span><span class="avatar-name">${esc(user)}</span>${icon('chevron-down')}</button>
              <div class="menu-pop hidden" id="user-menu">
                <div class="menu-head"><b>${esc(user)}</b><span>Control-plane owner</span></div>
                <button type="button" class="menu-item" id="menu-password">${icon('key-round')}Change password</button>
                <button type="button" class="menu-item danger" id="menu-logout">${icon('log-out')}Sign out</button>
              </div>
            </div>
          </div>
        </header>
        <div class="view" id="view"></div>
      </div>
    </div>`;
  }

  function parseRoute() {
    const h = (location.hash || '').replace(/^#\/?/, '').split('?')[0];
    return S.routes[h] ? h : 'overview';
  }

  function updateCrumb(route) {
    const el = $('#crumb-page');
    if (!el) return;
    const def = S.routes[route];
    el.textContent = def ? def.title : 'Overview';
    document.title = `${def ? def.title : 'Overview'} · Stratos`;
  }

  function updateClock() {
    const el = $('#top-clock');
    if (!el) return;
    const d = new Date();
    const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    el.textContent = `${days[d.getDay()]} ${d.getDate()} ${months[d.getMonth()]} · ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
  }

  function openSidebar() {
    const sb = $('#sidebar'), bd = $('#sidebar-backdrop');
    if (sb) sb.classList.add('open');
    if (bd) bd.classList.add('show');
  }
  function closeSidebar() {
    const sb = $('#sidebar'), bd = $('#sidebar-backdrop');
    if (sb) sb.classList.remove('open');
    if (bd) bd.classList.remove('show');
  }
  function hideMenu() {
    const m = $('#user-menu');
    if (m) m.classList.add('hidden');
  }

  function setLoading() {
    if (!view) return;
    view.innerHTML = `<div class="view-loading"><div class="loader-ring"></div><span>Loading…</span></div>`;
  }
  S.setLoading = setLoading;

  function renderError(err) {
    if (!view) return;
    view.innerHTML = `<div class="error-state"><div class="e-ico">${icon('triangle-alert')}</div><h3>Could not load this view</h3><p>${esc(err && err.message ? err.message : 'Unexpected error')}</p><button type="button" class="btn btn-secondary mt-12" data-action="retry">${icon('refresh-cw')}Try again</button></div>`;
    view.onclick = (e) => {
      const b = e.target.closest('[data-action="retry"]');
      if (b) navigate();
    };
    view.oninput = null; view.onchange = null; view.onsubmit = null;
  }
  S.renderError = renderError;

  function isTypingInView() {
    const a = document.activeElement;
    if (!a || !view || !view.contains(a)) return false;
    const tag = a.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || a.isContentEditable;
  }

  function stopPoll() {
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
  }

  function cleanupRoute() {
    stopPoll();
    if (state.activeTerminalCleanup) {
      try { state.activeTerminalCleanup(); } catch (err) { /* ignore */ }
      state.activeTerminalCleanup = null;
    }
    if (state.logTimer) { clearInterval(state.logTimer); state.logTimer = null; }
    closeModal(true);
    hideMenu();
    closeSidebar();
    if (view) {
      view.onclick = null; view.oninput = null; view.onchange = null; view.onsubmit = null; view.onkeydown = null;
    }
  }

  async function navigate() {
    if (!view) return;
    cleanupRoute();
    const route = parseRoute();
    state.route = route;
    const def = S.routes[route];
    $$('.nav-item').forEach((a) => a.classList.toggle('active', a.dataset.route === route));
    updateCrumb(route);
    if (!def) { renderError(new Error('That page does not exist.')); return; }
    try {
      await def.view(false);
    } catch (err) {
      if (state.route !== route) return;
      if (err && err.message === 'Your session has expired. Sign in again.') return;
      if (!def.silentErrors) renderError(err);
      else toast(err.message, 'error');
      return;
    }
    if (state.route !== route) return;
    if (def.tick) {
      state.pollTimer = setInterval(() => {
        if (state.route !== route || document.hidden) return;
        if ($('#modal-root') && $('#modal-root').innerHTML) return;
        if (isTypingInView()) return;
        try { Promise.resolve(def.tick()).catch(() => {}); } catch (err) { /* ignore */ }
      }, def.interval || 6000);
    }
  }
  S.navigate = navigate;

  async function refreshCurrent() {
    if (!view) return;
    const route = parseRoute();
    const def = S.routes[route];
    if (!def) return;
    try { await def.view(true); } catch (err) { console.error(err); }
  }
  S.refreshCurrent = refreshCurrent;

  function syncNav() {
    const set = (id, v) => { const el = $('#' + id); if (el) el.textContent = v == null ? '' : String(v); };
    const instCount = state.instances ? state.instances.length : (state.overview && state.overview.counts ? state.overview.counts.instances : 0);
    const svcCount = state.services ? state.services.length : (state.overview && state.overview.counts ? state.overview.counts.services : 0);
    const subCount = state.subsystems ? state.subsystems.length : (state.overview && state.overview.counts ? state.overview.counts.subsystems : 0);
    set('nav-count-instances', instCount || 0);
    set('nav-count-services', svcCount || 0);
    set('nav-count-subsystems', subCount || 0);
    ['linux', 'windows'].forEach((n) => {
      const el = $('#nav-dot-' + n);
      if (!el) return;
      const node = (state.nodes && state.nodes[n]) || null;
      el.className = 'nav-dot ' + (node ? (node.online ? 'on' : 'off') : '');
    });
    const aiDot = $('#nav-dot-ai');
    if (aiDot) aiDot.className = 'nav-dot ' + (state.aiOnline == null ? '' : (state.aiOnline ? 'on' : 'off'));
  }
  S.syncNav = syncNav;

  // -----------------------------------------------------------------------
  // Login / logout
  // -----------------------------------------------------------------------

  function loginHTML() {
    return `<div class="login-screen">
      <section class="login-art">
        <div>
          <div class="login-brand"><div class="brand-mark"><svg viewBox="0 0 64 64" width="26" height="26" aria-hidden="true"><defs><linearGradient id="lg1" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#5eead4"/><stop offset="1" stop-color="#818cf8"/></linearGradient></defs><path d="M32 9 51 20v24L32 55 13 44V20L32 9Z" fill="none" stroke="url(#lg1)" stroke-width="3.5" stroke-linejoin="round"/><path d="M32 9v46M13 20l38 24M51 20 13 44" stroke="url(#lg1)" stroke-width="2" opacity=".45"/><circle cx="32" cy="32" r="6.5" fill="url(#lg1)"/><circle cx="32" cy="9" r="3" fill="#5eead4"/><circle cx="51" cy="20" r="2.6" fill="#818cf8"/><circle cx="51" cy="44" r="2.6" fill="#5eead4"/><circle cx="32" cy="55" r="3" fill="#818cf8"/><circle cx="13" cy="44" r="2.6" fill="#5eead4"/><circle cx="13" cy="20" r="2.6" fill="#818cf8"/></svg></div><div><div class="brand-name">STRATOS</div><div class="brand-tag">CONTROL PLANE</div></div></div>
        </div>
        <div class="login-hero">
          <span class="login-eyebrow"><span class="dot green pulse"></span>Local cloud · Linux + Windows</span>
          <h1>Every machine.<br/>One control plane.</h1>
          <p class="lead">Run containers on Linux, supervise processes on Windows, and connect them through a single gateway — with cloud-style subsystems, quotas, API keys and root-level control when you need it.</p>
          <div class="login-features">
            <div class="login-feature">${icon('terminal')}<b>Linux, full access</b><span>Bash, systemd units, files and an optional root shell via privileged helper.</span></div>
            <div class="login-feature">${icon('app-window')}<b>Windows, admin control</b><span>Services, processes, PowerShell, files and supervised workloads.</span></div>
            <div class="login-feature">${icon('globe')}<b>Cross-OS fabric</b><span>Every service behind one gateway and probed from both operating systems.</span></div>
          </div>
          <div class="login-term">
            <div class="login-term-top"><i></i><i></i><i></i><span>stratos · local cloud</span></div>
            <div class="login-term-body">
              <div class="ln"><span class="g">●</span><span>linux</span><span class="d">linux-node</span><span class="v">ubuntu 24.04</span><span class="g">online</span></div>
              <div class="ln"><span class="g">●</span><span>windows</span><span class="d">win-node</span><span class="b">windows 11</span><span class="g">online</span></div>
              <div class="ln"><span class="c">→</span><span>gateway</span><span class="d">/gw/&lt;subsystem&gt;/&lt;service&gt;/</span><span class="v">2 routes reachable</span></div>
            </div>
          </div>
        </div>
        <div class="login-foot"><span class="dot green"></span>Runs locally on your machine. No data leaves this host.</div>
      </section>
      <section class="login-panel">
        <div class="login-card">
          <div class="mobile-brand"><div class="brand-mark">${icon('cloud-cog')}</div><div><div class="brand-name">STRATOS</div><div class="brand-tag">CONTROL PLANE</div></div></div>
          <h2>Welcome back</h2>
          <p class="sub">Sign in to your control plane to manage Linux, Windows and every subsystem between them.</p>
          <div class="form-error" id="login-error">${icon('triangle-alert')}<span></span></div>
          <form id="login-form" autocomplete="on" novalidate>
            <div class="field"><label for="login-user">Username</label><input class="input" id="login-user" name="username" value="admin" autocomplete="username" spellcheck="false" /></div>
            <div class="field"><label for="login-pass">Password</label><div class="input-wrap"><input class="input" id="login-pass" name="password" type="password" autocomplete="current-password" required /><button type="button" class="pw-toggle" id="pw-toggle" aria-label="Show password">Show</button></div></div>
            <button type="submit" class="btn btn-primary btn-lg" id="login-btn">${icon('arrow-up')}Sign in</button>
          </form>
          ${state.providers && state.providers.github_oauth ? `<div class="oauth-divider"><span>or</span></div><a class="btn btn-secondary btn-lg" href="/api/auth/oauth/github/start" style="width:100%;margin-top:0">${icon('git-branch')}Continue with GitHub</a>` : ''}
          <div class="login-help">First run? The generated admin password is stored on the host in <code>data/admin-password.txt</code> (inside the Stratos project folder). You can rotate it from the account menu after signing in.</div>
          <div class="login-secure">${icon('shield-check')}Session cookie is HttpOnly. API keys are stored hashed.</div>
        </div>
      </section>
    </div>`;
  }

  function showLogin(message = '') {
    const oauthMessages = {
      invalid_state: 'GitHub sign-in expired or its state did not match. Please try again.',
      not_allowed: 'That GitHub account is not on the Stratos allowlist.',
      exchange_failed: 'GitHub sign-in could not be completed. Check the OAuth app credentials and callback URL.',
      oauth_denied: 'GitHub authorization was cancelled.',
      disabled: 'GitHub OAuth is currently disabled.',
      missing_code: 'GitHub did not return an authorization code. Please try again.',
    };
    try {
      const sp = new URLSearchParams(location.search || '');
      const oerr = sp.get('oauth_error');
      if (oerr) {
        if (!message) message = oauthMessages[oerr] || 'GitHub sign-in failed. Please try again.';
        sp.delete('oauth_error');
        const q = sp.toString();
        history.replaceState(null, '', location.pathname + (q ? '?' + q : '') + (location.hash || ''));
      }
    } catch (e) { /* ignore */ }
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
    if (state.logTimer) { clearInterval(state.logTimer); state.logTimer = null; }
    if (S.activeTerminalCleanup) { try { S.activeTerminalCleanup(); } catch (err) {} S.activeTerminalCleanup = null; }
    view = null;
    closeModal(true);
    state.user = null;
    const app = $('#app');
    app.innerHTML = loginHTML();
    const form = $('#login-form');
    const pass = $('#login-pass');
    const errBox = $('#login-error');
    if (message) showFormError(errBox, message);
    $('#pw-toggle').addEventListener('click', () => {
      const show = pass.type === 'password';
      pass.type = show ? 'text' : 'password';
      $('#pw-toggle').textContent = show ? 'Hide' : 'Show';
    });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      errBox.classList.remove('show');
      const btn = $('#login-btn');
      const username = $('#login-user').value.trim();
      const password = pass.value;
      if (!username || !password) { showFormError(errBox, 'Enter your username and password.'); return; }
      setBtnBusy(btn, true);
      try {
        const res = await api('/auth/login', { method: 'POST', body: { username, password }, noAuthRedirect: true });
        state.user = res;
        try { history.replaceState(null, '', location.pathname + location.search + '#/overview'); } catch (err) {}
        showApp();
      } catch (err) {
        showFormError(errBox, err.message);
        setBtnBusy(btn, false);
        pass.focus();
        pass.select();
      }
    });
    setTimeout(() => { if ($('#login-user').value.trim() === 'admin') pass.focus(); else $('#login-user').focus(); }, 60);
  }
  S.showLogin = showLogin;

  async function logout() {
    try { await api('/auth/logout', { method: 'POST', noAuthRedirect: true }); } catch (err) { /* ignore */ }
    showLogin();
    toast('Signed out', 'info', 2200);
  }
  S.logout = logout;

  function showApp() {
    if (!state.user) { showLogin(); return; }
    closeModal(true);
    const app = $('#app');
    app.innerHTML = shellHTML();
    view = $('#view');
    S.getView = () => view;

    $('#mobile-menu-btn').addEventListener('click', openSidebar);
    $('#sidebar-backdrop').addEventListener('click', closeSidebar);
    $('#sidebar').addEventListener('click', (e) => { if (e.target.closest('.nav-item')) closeSidebar(); });
    $('#cmdk-btn').addEventListener('click', openCommandPalette);
    $('#refresh-btn').addEventListener('click', async () => {
      const b = $('#refresh-btn');
      const ic = b.querySelector('svg.icon');
      if (ic) ic.classList.add('spin');
      try {
        if (state.route === 'terminal' && state.reconnectTerminal) state.reconnectTerminal();
        else await refreshCurrent();
      } finally {
        setTimeout(() => { if (ic) ic.classList.remove('spin'); }, 420);
      }
    });
    $('#user-menu-btn').addEventListener('click', (e) => {
      e.stopPropagation();
      const m = $('#user-menu');
      if (m) m.classList.toggle('hidden');
    });
    document.addEventListener('click', () => hideMenu());
    $('#user-menu').addEventListener('click', (e) => {
      e.stopPropagation();
      if (e.target.closest('#menu-password')) { hideMenu(); openChangePasswordModal(); }
      else if (e.target.closest('#menu-logout')) { hideMenu(); logout(); }
    });

    if (!clockTimer) clockTimer = setInterval(updateClock, 1000);
    updateClock();
    syncNav();
    navigate();
  }
  S.showApp = showApp;

  // Expose shared helpers to views.js
  Object.assign(S, {
    $, $$, esc, icon, COLOR_HEX, COLOR_NAMES, OS_META, DEFAULT_PATHS,
    fmtNum, fmtCpu, fmtGb, fmtUptime, fmtDate, fmtFullDate, fmtMB, timeAgo, toDate, truncate,
    parseEnvText, hexForSubsystem, osChip, osIco, openLogsModal, openSubsystemModal, deleteSubsystem,
    rotateApiKey, openRegisterServiceModal, confirmDialog, showFormError, setBtnBusy, toast,
    closeModal, openModal,
  });

  // Global hashchange + window error safety
  window.addEventListener('hashchange', () => { if (view) navigate(); });
  window.addEventListener('unhandledrejection', (e) => {
    const msg = e.reason && e.reason.message ? e.reason.message : '';
    if (msg && msg.includes('session has expired')) return;
    console.error('Unhandled rejection', e.reason);
  });

  document.addEventListener('DOMContentLoaded', async () => {
    try {
      const prov = await fetch('/api/auth/providers', { credentials: 'same-origin' });
      if (prov.ok) state.providers = await prov.json();
    } catch (err) { /* default: password login only */ }
    try {
      const res = await fetch('/api/auth/me', { credentials: 'same-origin' });
      if (res.ok) {
        state.user = await res.json();
        showApp();
        return;
      }
    } catch (err) { /* fall through to login */ }
    showLogin();
  });
})();
