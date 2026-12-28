/* ==========================================================================
   Stratos views — pages rendered into #view, plus charts and topology
   ========================================================================== */
(() => {
  'use strict';

  const S = window.Stratos;
  const {
    state, routes, api, $, $$, esc, icon, COLOR_HEX, COLOR_NAMES, OS_META, DEFAULT_PATHS,
    fmtNum, fmtCpu, fmtGb, fmtUptime, fmtDate, fmtFullDate, fmtMB, timeAgo, truncate,
    hexForSubsystem, osChip, osIco, openLogsModal, openSubsystemModal, deleteSubsystem, rotateApiKey,
    openRegisterServiceModal, confirmDialog, showFormError, setBtnBusy, toast, closeModal,
    openModal, copyText, syncNav, refreshCurrent, setLoading, renderError, showApiKeyModal,
  } = S;

  const view = () => S.getView();

  // ---------------------------------------------------------------------------
  // Shared visual helpers
  // ---------------------------------------------------------------------------

  function rgba(hex, a) {
    const h = String(hex || '#5eead4').replace('#', '');
    const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
    const n = parseInt(full, 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }

  function telemetryChart(history, id) {
    const W = 600, H = 100, top = 8, bottom = 5;
    const data = Array.isArray(history) ? history : [];
    const y = (v) => H - bottom - (Math.max(0, Math.min(100, Number(v) || 0)) / 100) * (H - top - bottom);
    let grid = '';
    [25, 50, 75].forEach((gy) => { grid += `<line class="chart-grid" x1="0" x2="${W}" y1="${y(gy).toFixed(1)}" y2="${y(gy).toFixed(1)}"/>`; });
    let defs = '', body = '';
    const series = [{ key: 'cpu', color: '#5eead4' }, { key: 'mem', color: '#a78bfa' }];
    if (data.length) {
      series.forEach((s) => {
        let pts = data.map((d, i) => [data.length === 1 ? 2 : 2 + (i / (data.length - 1)) * (W - 4), y(d[s.key])]);
        if (pts.length === 1) pts = [pts[0], [W - 2, pts[0][1]]];
        const line = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ');
        const last = pts[pts.length - 1], first = pts[0];
        const area = `${line} L${last[0].toFixed(1)} ${H} L${first[0].toFixed(1)} ${H} Z`;
        defs += `<linearGradient id="${id}-${s.key}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${s.color}" stop-opacity="0.24"/><stop offset="1" stop-color="${s.color}" stop-opacity="0"/></linearGradient>`;
        body += `<path d="${area}" fill="url(#${id}-${s.key})"/><path d="${line}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`;
      });
    } else {
      body = `<line x1="0" x2="${W}" y1="${y(35)}" y2="${y(35)}" stroke="rgba(148,163,184,.25)" stroke-width="1.5" stroke-dasharray="4 6" vector-effect="non-scaling-stroke"/><line x1="0" x2="${W}" y1="${y(20)}" y2="${y(20)}" stroke="rgba(148,163,184,.13)" stroke-width="1.5" stroke-dasharray="4 6" vector-effect="non-scaling-stroke"/>`;
    }
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="CPU and memory telemetry"><defs>${defs}</defs>${grid}${body}</svg>`;
  }

  function chartLegend() {
    return `<div class="chart-legend"><span><i class="lg-dot" style="background:#5eead4"></i>CPU</span><span><i class="lg-dot" style="background:#a78bfa"></i>Memory</span></div>`;
  }

  function serviceReachable(svc) {
    const c = svc.checks || {};
    return !!((c.linux && c.linux.ok) || (c.windows && c.windows.ok));
  }

  function topologySVG(topo) {
    topo = topo || { services: [], instances: [] };
    const services = topo.services || [];
    const instances = topo.instances || [];
    const svcsL = services.filter((s) => s.target_node === 'linux');
    const svcsW = services.filter((s) => s.target_node === 'windows');
    const nodes = state.nodes || {};
    const lin = nodes.linux || { hostname: 'linux', online: false, cpu_pct: 0, mem_pct: 0, disk_pct: 0, os: 'Linux' };
    const win = nodes.windows || { hostname: 'windows', online: false, cpu_pct: 0, mem_pct: 0, disk_pct: 0, os: 'Windows' };
    const linInst = instances.filter((i) => i.node === 'linux').length;
    const winInst = instances.filter((i) => i.node === 'windows').length;

    const panel = (x, node, n, instCount, svcCount) => {
      const isL = node === 'linux';
      const color = isL ? '#fbbf24' : '#60a5fa';
      const online = !!n.online;
      return `
        <rect class="topo-panel ${isL ? 'topo-panel-linux' : 'topo-panel-windows'}" x="${x}" y="38" width="244" height="178" rx="15"/>
        <text class="topo-kicker" x="${x + 16}" y="62" fill="${color}">${isL ? 'LINUX NODE' : 'WINDOWS NODE'}</text>
        <circle cx="${x + 226}" cy="58" r="3.5" fill="${online ? '#34d399' : '#fb7185'}">${online ? '<animate attributeName="opacity" values="1;.4;1" dur="2.2s" repeatCount="indefinite"/>' : ''}</circle>
        <text class="topo-os" x="${x + 218}" y="62" text-anchor="end">${online ? 'online' : 'offline'}</text>
        <text class="topo-host" x="${x + 16}" y="88">${esc(truncate(n.hostname || node, 18))}</text>
        <text class="topo-os" x="${x + 16}" y="105">${esc(truncate(n.os || (isL ? 'Linux' : 'Windows'), 34))}</text>
        <text class="topo-metric-label" x="${x + 16}" y="132">CPU</text>
        <text class="topo-metric-label" x="${x + 88}" y="132">MEM</text>
        <text class="topo-metric-label" x="${x + 160}" y="132">DISK</text>
        <text class="topo-metric-value" x="${x + 16}" y="149">${fmtNum(n.cpu_pct || 0, 1)}%</text>
        <text class="topo-metric-value" x="${x + 88}" y="149">${fmtNum(n.mem_pct || 0, 1)}%</text>
        <text class="topo-metric-value" x="${x + 160}" y="149">${fmtNum(n.disk_pct || 0, 0)}%</text>
        <line x1="${x + 16}" y1="164" x2="${x + 228}" y2="164" stroke="rgba(148,163,184,.12)" stroke-width="1"/>
        <text class="topo-os" x="${x + 16}" y="186">${instCount} instance${instCount === 1 ? '' : 's'}</text>
        <text class="topo-os" x="${x + 228}" y="186" text-anchor="end">${svcCount} service route${svcCount === 1 ? '' : 's'}</text>
        <text class="topo-os" x="${x + 16}" y="203">${isL ? 'Docker containers · systemd' : 'Supervised PowerShell processes'}</text>`;
    };

    const pills = (list, x, node) => {
      const isL = node === 'linux';
      let out = '';
      if (!list.length) {
        out += `<text class="topo-none" x="${x + 2}" y="250">No ${isL ? 'Linux' : 'Windows'} services published yet</text>`;
      }
      list.slice(0, 4).forEach((s, i) => {
        const y = 224 + i * 29;
        const ok = serviceReachable(s);
        out += `<g>
          <rect class="topo-svc" x="${x}" y="${y}" width="244" height="24" rx="7"/>
          <circle cx="${x + 12}" cy="${y + 12}" r="3" fill="${ok ? '#34d399' : '#64748b'}"/>
          <text class="topo-svc-name" x="${x + 21}" y="${y + 15.5}">${esc(truncate(s.name, 21))}</text>
          <text class="topo-svc-meta" x="${x + 234}" y="${y + 15.5}" text-anchor="end">${esc(s.subsystem_id.replace('sub-', ''))} · :${s.host_port}</text>
        </g>`;
      });
      if (list.length > 4) out += `<text class="topo-more" x="${x + 2}" y="${224 + 4 * 29 + 8}">+${list.length - 4} more in Services</text>`;
      return out;
    };

    const leftLine = 'M 262 127 C 312 127 342 127 392 127';
    const rightLine = 'M 508 127 C 558 127 588 127 638 127';
    const maxRows = Math.min(4, Math.max(svcsL.length, svcsW.length, 1));
    const hasMore = svcsL.length > 4 || svcsW.length > 4;
    const svgH = 224 + maxRows * 29 + (hasMore ? 36 : 12);
    return `<svg class="topo-svg" viewBox="0 0 900 ${svgH}" role="img" aria-label="Cross-OS service fabric">
      <defs>
        <linearGradient id="topoGrad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#5eead4"/><stop offset="1" stop-color="#818cf8"/></linearGradient>
      </defs>
      <path class="topo-line" d="${leftLine}"/><path class="topo-line" d="${rightLine}"/>
      ${svcsL.length ? `<path class="topo-line-live linux" d="${leftLine}"/>` : ''}
      ${svcsW.length ? `<path class="topo-line-live windows" d="${rightLine}"/>` : ''}
      ${panel(18, 'linux', lin, linInst, svcsL.length)}
      ${panel(638, 'windows', win, winInst, svcsW.length)}
      <circle class="topo-gw-halo" cx="450" cy="127" r="60"><animate attributeName="r" values="55;66;55" dur="4.2s" repeatCount="indefinite"/></circle>
      <circle class="topo-gw-ring" cx="450" cy="127" r="43"/>
      <g transform="translate(428 105) scale(0.6875)">
        <path d="M32 9 51 20v24L32 55 13 44V20L32 9Z" fill="none" stroke="url(#topoGrad)" stroke-width="3.6" stroke-linejoin="round"/>
        <path d="M32 9v46M13 20l38 24M51 20 13 44" stroke="url(#topoGrad)" stroke-width="2" opacity=".45"/>
        <circle cx="32" cy="32" r="6.5" fill="url(#topoGrad)"/>
        <circle cx="32" cy="9" r="3" fill="#5eead4"/><circle cx="51" cy="20" r="2.6" fill="#818cf8"/><circle cx="51" cy="44" r="2.6" fill="#5eead4"/><circle cx="32" cy="55" r="3" fill="#818cf8"/><circle cx="13" cy="44" r="2.6" fill="#5eead4"/><circle cx="13" cy="20" r="2.6" fill="#818cf8"/>
      </g>
      <text class="topo-gw-label" x="450" y="198" text-anchor="middle">STRATOS GATEWAY</text>
      <text class="topo-gw-sub" x="450" y="215" text-anchor="middle">${services.length} route${services.length === 1 ? '' : 's'} · ${svcsL.length} Linux · ${svcsW.length} Windows</text>
      ${pills(svcsL, 18, 'linux')}
      ${pills(svcsW, 638, 'windows')}
    </svg>`;
  }

  const EVENT_META = {
    'subsystem.create': { icon: 'layers', label: 'Subsystem created' },
    'subsystem.update': { icon: 'pencil', label: 'Subsystem updated' },
    'subsystem.rotate_key': { icon: 'key-round', label: 'API key rotated' },
    'subsystem.delete': { icon: 'trash-2', label: 'Subsystem deleted' },
    'instance.launch': { icon: 'play', label: 'Instance launched' },
    'instance.start': { icon: 'play', label: 'Instance started' },
    'instance.stop': { icon: 'square', label: 'Instance stopped' },
    'instance.restart': { icon: 'rotate-cw', label: 'Instance restarted' },
    'instance.delete': { icon: 'trash-2', label: 'Instance deleted' },
    'system.recover': { icon: 'shield-check', label: 'Boot recovery' },
    'service.register': { icon: 'link-2', label: 'Service registered' },
    'service.delete': { icon: 'x', label: 'Service removed' },
    'service.test': { icon: 'zap', label: 'Reachability tested' },
    'volume.create': { icon: 'hard-drive', label: 'Volume created' },
    'volume.delete': { icon: 'trash-2', label: 'Volume deleted' },
    'systemd.action': { icon: 'settings', label: 'Systemd action' },
    'win_service.action': { icon: 'app-window', label: 'Windows service action' },
    'process.kill': { icon: 'zap', label: 'Process killed' },
    'file.write': { icon: 'file-text', label: 'File written' },
    'file.mkdir': { icon: 'folder-plus', label: 'Folder created' },
    'file.delete': { icon: 'trash-2', label: 'File deleted' },
    'auth.login': { icon: 'arrow-up', label: 'Signed in' },
    'auth.logout': { icon: 'log-out', label: 'Signed out' },
    'auth.password': { icon: 'lock', label: 'Password changed' },
    'secret.create': { icon: 'key-round', label: 'Secret stored' },
    'secret.update': { icon: 'key-round', label: 'Secret updated' },
    'secret.rotate': { icon: 'rotate-cw', label: 'Secret rotated' },
    'secret.delete': { icon: 'trash-2', label: 'Secret deleted' },
    'blueprint.create': { icon: 'blocks', label: 'Blueprint created' },
    'blueprint.delete': { icon: 'trash-2', label: 'Blueprint deleted' },
    'blueprint.deploy': { icon: 'play', label: 'Blueprint deployed' },
    'deployment.succeeded': { icon: 'circle-check', label: 'Deployment succeeded' },
    'deployment.failed': { icon: 'x', label: 'Deployment failed' },
    'deployment.rollback': { icon: 'rotate-cw', label: 'Deployment rolled back' },
    'health.update': { icon: 'shield-check', label: 'Health check updated' },
    'health.run': { icon: 'zap', label: 'Health probe run' },
    'health.down': { icon: 'triangle-alert', label: 'Service down' },
    'health.recovered': { icon: 'circle-check', label: 'Service recovered' },
    'health.auto_restart': { icon: 'rotate-cw', label: 'Auto-restart triggered' },
    'alert.create': { icon: 'zap', label: 'Alert channel added' },
    'alert.update': { icon: 'pencil', label: 'Alert channel updated' },
    'alert.delete': { icon: 'trash-2', label: 'Alert channel deleted' },
    'alert.test': { icon: 'zap', label: 'Alert test sent' },
    'job.create': { icon: 'clock', label: 'Scheduled job created' },
    'job.update': { icon: 'pencil', label: 'Scheduled job updated' },
    'job.delete': { icon: 'trash-2', label: 'Scheduled job deleted' },
    'job.run': { icon: 'play', label: 'Scheduled job ran' },
    'backup.create': { icon: 'hard-drive', label: 'Backup created' },
    'backup.restore': { icon: 'rotate-cw', label: 'Backup restored' },
    'backup.delete': { icon: 'trash-2', label: 'Backup deleted' },
    'win_task.action': { icon: 'list-checks', label: 'Scheduled task action' },
    'win_firewall.action': { icon: 'shield-check', label: 'Firewall rule action' },
    'build.create': { icon: 'workflow', label: 'Build configured' },
    'build.update': { icon: 'pencil', label: 'Build updated' },
    'build.delete': { icon: 'trash-2', label: 'Build deleted' },
    'build.rotate_webhook': { icon: 'key-round', label: 'Webhook secret rotated' },
    'build.succeeded': { icon: 'circle-check', label: 'Build succeeded' },
    'build.failed': { icon: 'x', label: 'Build failed' },
    'build.deploy': { icon: 'play', label: 'Build deployment' },
    'access.update': { icon: 'lock', label: 'Access settings updated' },
    'access.tailscale_enable': { icon: 'globe', label: 'Tailscale Serve enabled' },
    'access.tailscale_disable': { icon: 'globe', label: 'Tailscale Serve disabled' },
    'auth.oauth.start': { icon: 'log-out', label: 'OAuth sign-in started' },
  };

  function eventInfo(ev) {
    const m = EVENT_META[ev.action];
    if (m) return m;
    const label = String(ev.action || 'event').split('.').map((x) => x.charAt(0).toUpperCase() + x.slice(1)).join(' ');
    return { icon: 'zap', label };
  }

  function feedHTML(events) {
    if (!events || !events.length) {
      return `<div class="empty sm"><div class="empty-ico">${icon('activity')}</div><h3>Nothing has happened yet</h3><p>Create a subsystem or launch an instance and the audit trail will appear here.</p></div>`;
    }
    return `<div class="feed">${events.map((ev) => {
      const info = eventInfo(ev);
      const tone = ev.status === 'ok' ? 'ok' : 'error';
      return `<div class="feed-item">
        <div class="feed-ico ${tone}">${icon(info.icon)}</div>
        <div class="feed-main">
          <div class="feed-title">${esc(info.label)} <span>· ${esc(truncate(ev.target || '', 46))}</span></div>
          ${ev.detail ? `<div class="feed-detail">${esc(ev.detail)}</div>` : ''}
        </div>
        <div class="feed-time" title="${esc(fmtFullDate(ev.ts))}">${esc(timeAgo(ev.ts))}</div>
      </div>`;
    }).join('')}</div>`;
  }

  function statCard(iconName, label, value, meta, color) {
    return `<div class="stat-card" style="--glow:${rgba(color, 0.16)}">
      <div class="stat-top"><span class="stat-label">${esc(label)}</span><span class="stat-icon" style="--iconc:${color};--iconbg:${rgba(color, 0.11)}">${icon(iconName)}</span></div>
      <div class="stat-value">${value}</div>
      <div class="stat-meta">${meta}</div>
    </div>`;
  }

  // ---------------------------------------------------------------------------
  // Overview
  // ---------------------------------------------------------------------------

  async function viewOverview(soft = false) {
    if (state.route !== 'overview') return;
    if (!soft) setLoading();
    const data = await api('/overview');
    if (state.route !== 'overview') return;
    state.overview = data;
    state.nodes = {};
    (data.nodes || []).forEach((n) => { state.nodes[n.id] = n; });
    state.subsystems = data.subsystems || [];
    state.instances = data.instances || [];
    state.services = data.services || [];
    state.volumes = data.volumes || [];
    state.events = data.events || [];
    state.topology = data.topology || { services: [], instances: [] };
    drawOverview();
    syncNav();
  }

  function nodeCardHTML(n) {
    const id = n.id;
    const m = OS_META[id];
    const online = !!n.online;
    const ip = (n.ips && n.ips.length) ? n.ips[0].ip : '';
    const metrics = online ? `
      <div class="node-metrics">
        <div>
          <div class="nm-label">CPU</div>
          <div class="nm-value">${fmtNum(n.cpu_pct || 0, 1)}<small>%</small></div>
          <div class="nm-sub">${n.cpu_count || '—'} threads</div>
          <div class="bar mt-8"><i style="width:${Math.min(100, n.cpu_pct || 0)}%;--bar-c:#5eead4"></i></div>
        </div>
        <div>
          <div class="nm-label">Memory</div>
          <div class="nm-value">${fmtNum(n.mem_pct || 0, 1)}<small>%</small></div>
          <div class="nm-sub">${fmtGb(n.mem_used_mb)} / ${fmtGb(n.mem_total_mb)} GB</div>
          <div class="bar mt-8"><i style="width:${Math.min(100, n.mem_pct || 0)}%;--bar-c:#a78bfa"></i></div>
        </div>
        <div>
          <div class="nm-label">Disk</div>
          <div class="nm-value">${fmtNum(n.disk_pct || 0, 1)}<small>%</small></div>
          <div class="nm-sub">${fmtNum(n.disk_used_gb || 0, 1)} / ${fmtNum(n.disk_total_gb || 0, 0)} GB</div>
          <div class="bar mt-8"><i style="width:${Math.min(100, n.disk_pct || 0)}%;--bar-c:#60a5fa"></i></div>
        </div>
      </div>
      <div class="node-chart-wrap">
        ${chartLegend()}
        <div class="node-chart">${telemetryChart(n.history, `ov-${id}`)}</div>
      </div>` : `
      <div class="notice danger" style="margin:0">${icon('triangle-alert')}<div class="grow"><b>${esc(m.label)} node is unreachable.</b> ${esc(n.error || 'No telemetry is available right now.')}</div></div>`;

    return `<section class="card node-card ${id}">
      <div class="node-head">
        <div class="node-id">
          ${osIco(id)}
          <div style="min-width:0">
            <div class="node-name">${esc(n.hostname || m.label)}</div>
            <div class="node-os"><span>${esc(n.os || m.label)}</span>${n.version ? `<span>· ${esc(n.version)}</span>` : ''}</div>
          </div>
        </div>
        <div class="node-head-right">
          <span class="badge ${online ? 'green' : 'red'}"><span class="dot ${online ? 'green pulse' : 'red'}"></span>${online ? 'Online' : 'Offline'}</span>
        </div>
      </div>
      ${metrics}
      <div class="node-foot">
        <div class="node-foot-left">
          <span>${icon('clock')}${online ? fmtUptime(n.uptime_s) : '—'} uptime</span>
          <span>${icon('activity')}${online ? (n.processes || '—') + ' processes' : 'no data'}</span>
          ${ip ? `<span>${icon('network')}${esc(ip)}</span>` : ''}
        </div>
        <div class="inline-row" style="flex:none">
          <button type="button" class="btn btn-ghost btn-sm" data-action="node-terminal" data-node="${id}">${icon('terminal')}Terminal</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="node-open" data-node="${id}">Details ${icon('chevron-right')}</button>
        </div>
      </div>
    </section>`;
  }

  function drawOverview() {
    const v = view();
    const data = state.overview;
    if (!v || !data) return;
    const counts = data.counts || {};
    const lin = state.nodes.linux || { online: false };
    const win = state.nodes.windows || { online: false };
    const bothOnline = !!(lin.online && win.online);
    const onlineCount = (lin.online ? 1 : 0) + (win.online ? 1 : 0);
    const banner = bothOnline
      ? `<div class="notice ok">${icon('shield-check')}<div class="grow"><b>All systems operational.</b> Linux and Windows nodes are online, Docker is running, and the gateway is accepting routes.</div><a class="card-link" href="#/activity">View activity ${icon('chevron-right')}</a></div>`
      : `<div class="notice warn">${icon('triangle-alert')}<div class="grow"><b>${onlineCount} of 2 nodes online.</b> ${!lin.online ? 'The Linux node is not reporting telemetry. ' : ''}${!win.online ? 'The Windows node is unreachable — check WSL interoperability and PowerShell. ' : ''}Instance launches may fail until both nodes respond.</div><button type="button" class="btn btn-secondary btn-sm" data-action="refresh-overview">${icon('refresh-cw')}Retry</button></div>`;

    const linuxInst = state.instances.filter((i) => i.node === 'linux').length;
    const winInst = state.instances.filter((i) => i.node === 'windows').length;
    const linuxSvc = state.services.filter((s) => s.target_node === 'linux').length;
    const winSvc = state.services.filter((s) => s.target_node === 'windows').length;

    const stats = `<div class="stats-grid">
      ${statCard('layers', 'Subsystems', String(counts.subsystems || 0), `Isolated networks, quotas &amp; API keys`, '#2dd4bf')}
      ${statCard('box', 'Running instances', `${counts.instances_running || 0}<small> / ${counts.instances || 0}</small>`, `<b>${linuxInst}</b> Linux · <b>${winInst}</b> Windows`, '#a78bfa')}
      ${statCard('globe', 'Gateway services', String(counts.services || 0), `<b>${counts.services_online || 0}</b> reachable now · ${linuxSvc}L / ${winSvc}W targets`, '#60a5fa')}
      ${statCard('link-2', 'Cross-OS links', String(counts.cross_os_links || 0), 'verified over the gateway in both directions', '#fbbf24')}
    </div>`;

    const subs = state.subsystems || [];
    const utilRows = subs.slice(0, 4).map((s) => {
      const c = COLOR_HEX[s.color] || '#2dd4bf';
      const u = s.usage || {};
      const pct = Math.min(100, Math.round(((u.vcpu || 0) / Math.max(0.25, s.quota_vcpu || 1)) * 100));
      return `<div class="quota-item">
        <div class="quota-item-top">
          <div class="quota-item-name"><span class="swatch" style="background:${c}"></span><span class="truncate">${esc(s.name)}</span></div>
          <div class="quota-item-val">${fmtNum(u.vcpu || 0)} / ${fmtNum(s.quota_vcpu)} vCPU · ${fmtNum(u.memory_mb || 0)} / ${fmtNum(s.quota_memory_mb)} MB</div>
        </div>
        <div class="bar thin"><i style="width:${Math.max(2, pct)}%;--bar-c:${c}"></i></div>
      </div>`;
    }).join('');
    const utilCard = `<section class="card">
      <div class="card-head">
        <div><div class="card-title">Subsystem utilization</div><div class="card-sub">Compute allocated against each subsystem's quota</div></div>
        <a class="card-link" href="#/subsystems">Manage ${icon('chevron-right')}</a>
      </div>
      <div class="card-body">
        ${subs.length ? `<div class="quota-list">${utilRows}</div>${subs.length > 4 ? `<div class="hint" style="margin-top:12px">+${subs.length - 4} more subsystem${subs.length - 4 === 1 ? '' : 's'} in Subsystems</div>` : ''}` : `<div class="empty sm" style="padding:18px 8px 10px"><div class="empty-ico">${icon('layers')}</div><h3>No subsystems yet</h3><p>Create an isolated environment with its own network, quotas and API key — your first “AWS account” on this machine.</p><button type="button" class="btn btn-primary btn-sm" data-action="new-subsystem">${icon('plus')}Create subsystem</button></div>`}
      </div>
    </section>`;

    const quickCard = `<section class="card">
      <div class="card-head">
        <div><div class="card-title">Quick actions</div><div class="card-sub">Common control-plane operations</div></div>
      </div>
      <div class="card-body">
        <div class="quick-list">
          <button type="button" class="quick-item" data-action="launch"><span class="qi-ico">${icon('box')}</span><span class="qi-main"><span class="qi-title">Launch instance</span><span class="qi-sub">Linux container or Windows process</span></span>${icon('chevron-right')}</button>
          <button type="button" class="quick-item" data-action="goto" data-route="subsystems"><span class="qi-ico">${icon('layers')}</span><span class="qi-main"><span class="qi-title">Create a subsystem</span><span class="qi-sub">Network, quotas, workspace, API key</span></span>${icon('chevron-right')}</button>
          <button type="button" class="quick-item" data-action="node-terminal" data-node="linux"><span class="qi-ico">${icon('terminal')}</span><span class="qi-main"><span class="qi-title">Open Linux terminal</span><span class="qi-sub">Bash PTY — root shell one toggle away</span></span>${icon('chevron-right')}</button>
          <button type="button" class="quick-item" data-action="node-terminal" data-node="windows"><span class="qi-ico">${icon('app-window')}</span><span class="qi-main"><span class="qi-title">Open Windows PowerShell</span><span class="qi-sub">Run commands on the Windows host</span></span>${icon('chevron-right')}</button>
          <button type="button" class="quick-item" data-action="goto" data-route="services"><span class="qi-ico">${icon('globe')}</span><span class="qi-main"><span class="qi-title">Inspect service fabric</span><span class="qi-sub">Gateway routes and reachability</span></span>${icon('chevron-right')}</button>
        </div>
      </div>
    </section>`;

    v.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">Mission control</h1>
          <p class="page-sub">Live view of your local cloud across Linux and Windows — telemetry, workloads, gateway routes and the audit trail.</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-secondary" data-action="new-subsystem">${icon('layers')}New subsystem</button>
          <button type="button" class="btn btn-primary" data-action="launch">${icon('plus')}Launch instance</button>
        </div>
      </div>
      ${banner}
      ${stats}
      <div class="nodes-grid">${nodeCardHTML(lin)}${nodeCardHTML(win)}</div>
      <div class="grid-main">
        <section class="card">
          <div class="card-head">
            <div><div class="card-title">Service fabric</div><div class="card-sub">How Linux, Windows and the gateway connect right now</div></div>
            <a class="card-link" href="#/services">All services ${icon('chevron-right')}</a>
          </div>
          <div class="topo-body">${topologySVG(state.topology)}</div>
        </section>
        <section class="card">
          <div class="card-head">
            <div><div class="card-title">Recent activity</div><div class="card-sub">Audit trail of control-plane operations</div></div>
            <a class="card-link" href="#/activity">View all ${icon('chevron-right')}</a>
          </div>
          <div class="card-body" style="padding-top:14px">${feedHTML(state.events.slice(0, 7))}</div>
        </section>
      </div>
      <div class="grid-half">${utilCard}${quickCard}</div>`;

    v.onclick = async (e) => {
      const b = e.target.closest('[data-action]');
      if (!b) return;
      const action = b.dataset.action;
      if (action === 'launch') openLaunchModalSafe();
      else if (action === 'new-subsystem') openSubsystemModal();
      else if (action === 'node-open') S.go('node/' + b.dataset.node);
      else if (action === 'node-terminal') { state.terminalPref = { node: b.dataset.node, root: false }; S.go('terminal'); }
      else if (action === 'goto') S.go(b.dataset.route);
      else if (action === 'refresh-overview') { await viewOverview(true); }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  // Small wrappers so views can call helpers without circular issues.
  function openLaunchModalSafe(preselect) {
    if (S.openLaunchModal) S.openLaunchModal(preselect);
  }

  // ---------------------------------------------------------------------------
  // Subsystems
  // ---------------------------------------------------------------------------

  function quotaBar(label, used, total, unit, pct, color) {
    const p = Math.max(0, Math.min(100, Number(pct) || 0));
    const over = Number(pct) > 100;
    return `<div>
      <div class="quota-label"><span>${esc(label)}</span><span class="${over ? 'over' : ''}">${esc(used)} / ${esc(total)}${unit ? ' ' + esc(unit) : ''}</span></div>
      <div class="bar thin"><i style="width:${p}%;--bar-c:${over ? '#fb7185' : color}"></i></div>
    </div>`;
  }

  function subsystemCard(s) {
    const c = COLOR_HEX[s.color] || '#2dd4bf';
    const u = s.usage || {};
    const pctV = s.quota_vcpu ? ((u.vcpu || 0) / s.quota_vcpu) * 100 : 0;
    const pctM = s.quota_memory_mb ? ((u.memory_mb || 0) / s.quota_memory_mb) * 100 : 0;
    const pctI = s.quota_instances ? ((u.instances || 0) / s.quota_instances) * 100 : 0;
    const pctVl = s.quota_volumes ? ((u.volumes || 0) / s.quota_volumes) * 100 : 0;
    return `<article class="card sub-card" style="--c:${c}">
      <div class="sub-head">
        <div class="sub-title-wrap">
          <div class="sub-mark">${icon('layers')}</div>
          <div style="min-width:0">
            <div class="sub-name">${esc(s.name)}</div>
            <div class="sub-idline"><code>${esc(s.id)}</code><span>·</span><span class="mono">${esc(s.cidr)}</span></div>
          </div>
        </div>
        <span class="badge green"><span class="dot green"></span>${esc(s.status || 'active')}</span>
      </div>
      <div class="sub-desc">${s.description ? esc(s.description) : '<span class="dim">No description for this environment.</span>'}</div>
      <div class="quota-grid">
        ${quotaBar('vCPU', fmtNum(u.vcpu || 0), fmtNum(s.quota_vcpu), '', pctV, c)}
        ${quotaBar('Memory', fmtNum(u.memory_mb || 0), fmtNum(s.quota_memory_mb) + ' MB', '', pctM, c)}
        ${quotaBar('Instances', String(u.instances || 0), String(s.quota_instances), '', pctI, c)}
        ${quotaBar('Volumes', String(u.volumes || 0), String(s.quota_volumes), '', pctVl, c)}
      </div>
      <div class="sub-meta">
        <span title="Isolated Docker network">${icon('network')}<code>stratos-${esc(s.id)}</code></span>
        <span title="Gateway routes">${icon('globe')}${u.services || 0} service${(u.services || 0) === 1 ? '' : 's'}</span>
        <span title="API key prefix">${icon('key-round')}<code>${esc(s.api_key_prefix || '—')}…</code></span>
        <span title="Supervised processes and workspace">${icon('app-window')}Windows workspace</span>
      </div>
      <div class="sub-foot">
        <div class="sub-foot-info">Created ${esc(fmtDate(s.created_at))}</div>
        <div class="sub-foot-actions">
          <button type="button" class="btn btn-ghost btn-sm" data-action="edit" data-id="${esc(s.id)}">${icon('pencil')}Edit quotas</button>
          <button type="button" class="btn btn-ghost btn-sm" data-action="rotate" data-id="${esc(s.id)}">${icon('key-round')}Rotate key</button>
          <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-action="delete" data-id="${esc(s.id)}" title="Delete subsystem" aria-label="Delete subsystem">${icon('trash-2')}</button>
        </div>
      </div>
    </article>`;
  }

  async function viewSubsystems(soft = false) {
    if (state.route !== 'subsystems') return;
    if (!soft) setLoading();
    const res = await api('/subsystems');
    if (state.route !== 'subsystems') return;
    state.subsystems = res.subsystems || [];
    syncNav();
    const v = view();
    const subs = state.subsystems;
    v.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">Subsystems</h1>
          <p class="page-sub">AWS-style accounts on your own hardware: each one owns an isolated Docker network, a Windows workspace, hard quotas and its own gateway API key.</p>
        </div>
        <div class="page-actions"><button type="button" class="btn btn-primary" data-action="new-subsystem">${icon('plus')}New subsystem</button></div>
      </div>
      ${subs.length ? `<div class="sub-grid">${subs.map(subsystemCard).join('')}</div>` : `
        <div class="card"><div class="empty">
          <div class="empty-ico">${icon('layers')}</div>
          <h3>Create your first subsystem</h3>
          <p>Think of it as an account or VPC: a private network range, CPU / memory / instance / volume quotas, a workspace on Windows, and an API key that only unlocks its own gateway routes.</p>
          <button type="button" class="btn btn-primary" data-action="new-subsystem">${icon('plus')}Create subsystem</button>
        </div></div>`}
      <div class="hint" style="margin-top:14px">Deleting a subsystem tears down its Docker network, all instances, services, volumes and the Windows workspace. Volumes attached to instances cannot be deleted on their own.</div>`;

    v.onclick = async (e) => {
      const b = e.target.closest('[data-action]');
      if (!b) return;
      const sub = (state.subsystems || []).find((s) => s.id === b.dataset.id);
      if (b.dataset.action === 'new-subsystem') openSubsystemModal();
      else if (b.dataset.action === 'edit' && sub) openSubsystemModal(sub, { onDone: () => refreshCurrent() });
      else if (b.dataset.action === 'rotate' && sub) rotateApiKey(sub);
      else if (b.dataset.action === 'delete' && sub) deleteSubsystem(sub);
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  // ---------------------------------------------------------------------------
  // Instances
  // ---------------------------------------------------------------------------

  function instanceStatusBadge(i) {
    const map = {
      running: ['green', 'Running', 'pulse'], stopped: ['gray', 'Stopped', ''],
      exited: ['amber', 'Exited', ''], failed: ['red', 'Failed', ''], missing: ['red', 'Missing', ''],
      provisioning: ['blue', 'Starting', 'pulse'],
    };
    const [cls, label, pulse] = map[i.status] || ['gray', i.status || 'Unknown', ''];
    return `<span class="badge ${cls}" title="${esc(i.status_detail || i.status || '')}"><span class="dot ${cls === 'gray' ? '' : cls} ${pulse}"></span>${label}</span>`;
  }

  function instanceMatches(i, f) {
    if (f === 'all') return true;
    if (f === 'running') return i.status === 'running';
    if (f === 'stopped') return i.status !== 'running';
    return i.node === f;
  }

  function drawInstances() {
    const v = view();
    if (!v) return;
    const all = state.instances || [];
    const filter = state.instanceFilter || 'all';
    const counts = {
      all: all.length, running: all.filter((i) => i.status === 'running').length,
      stopped: all.filter((i) => i.status !== 'running').length,
      linux: all.filter((i) => i.node === 'linux').length, windows: all.filter((i) => i.node === 'windows').length,
    };
    const tabs = [
      ['all', 'All', counts.all], ['running', 'Running', counts.running], ['stopped', 'Not running', counts.stopped],
      ['linux', 'Linux', counts.linux], ['windows', 'Windows', counts.windows],
    ].map(([k, label, n]) => `<button type="button" class="pill-tab ${filter === k ? 'active' : ''}" data-inst-filter="${k}">${label}<span class="n">${n}</span></button>`).join('');
    const rows = all.filter((i) => instanceMatches(i, filter));

    const table = rows.length ? `<div class="table-wrap"><table class="data">
      <thead><tr><th>Instance</th><th>Subsystem</th><th>Node</th><th>Runtime</th><th>Size</th><th>Endpoint</th><th>Status</th><th class="actions">Actions</th></tr></thead>
      <tbody>${rows.map((i) => {
        const sc = hexForSubsystem(i.subsystem_id);
        const isHost = i.kind === 'host';
        const runtimeMain = isHost ? 'Colibri · host service' : (i.node === 'linux' ? i.image : (i.template === 'echo' ? 'PowerShell · HTTP echo' : 'PowerShell · custom'));
        const runtimeSub = isHost ? 'local LLM gateway · managed by Stratos' : (i.node === 'linux' ? (i.command ? truncate(i.command, 34) : `template · ${i.template || 'custom'}`) : (i.template === 'echo' ? 'built-in listener' : truncate(i.command || '', 34)));
        let endpoint = '<span class="dim">internal only</span>';
        if (i.host_port) {
          endpoint = `<span class="mono" style="font-size:12px">:${i.host_port}</span>${i.service_slug ? ` <a class="link" style="font-size:11.5px;margin-left:5px" href="/gw/${esc(i.subsystem_id)}/${esc(i.service_slug)}/" target="_blank" rel="noopener" title="Open gateway route">service ↗</a>` : ` <span class="dim" style="font-size:11.5px">no service</span>`}`;
        }
        const running = i.status === 'running';
        return `<tr>
          <td><div class="cell-entity">${osIco(i.node, 'sm')}<div class="cell-stack"><div class="cell-main">${esc(i.name)}</div><div class="cell-sub mono">${esc(i.id)}</div></div></div></td>
          <td><span style="display:inline-flex;align-items:center;gap:6px"><span style="width:8px;height:8px;border-radius:3px;background:${sc};flex:none"></span>${esc(i.subsystem_name || '—')}</span></td>
          <td>${osChip(i.node)}</td>
          <td><div class="cell-stack"><div class="cell-main" style="font-family:var(--mono);font-size:11.8px;font-weight:500">${esc(truncate(runtimeMain, 28))}</div><div class="cell-sub" title="${esc(i.command || '')}">${esc(runtimeSub)}</div></div></td>
          <td>${isHost ? '<div class="cell-main" style="font-size:12.3px">Host process</div><div class="cell-sub">no container quota</div>' : `<div class="cell-main" style="font-size:12.3px">${fmtCpu(i.cpu)} vCPU</div><div class="cell-sub">${fmtMB(i.memory_mb)}</div>`}</td>
          <td>${endpoint}</td>
          <td>${instanceStatusBadge(i)}</td>
          <td class="actions"><div class="cell-actions">
            ${i.node === 'linux' && !isHost ? `<button type="button" class="btn btn-ghost btn-icon btn-sm" data-inst-action="terminal" data-id="${esc(i.id)}" ${running ? 'title="Open container shell" aria-label="Open container shell"' : 'disabled title="Start the instance to open a shell" aria-label="Open container shell"'} >${icon('terminal')}</button>` : ''}
            <button type="button" class="btn btn-ghost btn-icon btn-sm" data-inst-action="logs" data-id="${esc(i.id)}" title="View logs" aria-label="View logs">${icon('file-text')}</button>
            ${running
              ? `<button type="button" class="btn btn-ghost btn-icon btn-sm" data-inst-action="stop" data-id="${esc(i.id)}" title="Stop instance" aria-label="Stop">${icon('square')}</button>`
              : `<button type="button" class="btn btn-ghost btn-icon btn-sm" data-inst-action="start" data-id="${esc(i.id)}" title="Start instance" aria-label="Start">${icon('play')}</button>`}
            <button type="button" class="btn btn-ghost btn-icon btn-sm" data-inst-action="restart" data-id="${esc(i.id)}" title="Restart instance" aria-label="Restart">${icon('rotate-cw')}</button>
            <span class="actions-sep"></span>
            <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-inst-action="delete" data-id="${esc(i.id)}" title="Delete instance" aria-label="Delete">${icon('trash-2')}</button>
          </div></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>` : all.length
      ? `<div class="table-empty">No instances match this filter. <button type="button" class="btn btn-ghost btn-sm" data-inst-filter="all">Show all</button></div>`
      : `<div class="empty">
          <div class="empty-ico">${icon('box')}</div>
          <h3>No instances yet</h3>
          <p>Launch an Nginx or Python container on Linux, spin up an HTTP echo API on Windows, or run your own image or PowerShell command inside a subsystem.</p>
          <button type="button" class="btn btn-primary" data-action="launch">${icon('plus')}Launch instance</button>
        </div>`;

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Instances</h1><p class="page-sub">Containers on Linux and supervised processes on Windows. Each runs inside its subsystem's network and counts against its quotas.</p></div>
        <div class="page-actions"><button type="button" class="btn btn-primary" data-action="launch">${icon('plus')}Launch instance</button></div>
      </div>
      <section class="card">
        <div class="toolbar"><div class="toolbar-left"><div class="pill-tabs">${tabs}</div></div><div class="toolbar-right"><span class="dim" style="font-size:12px">${rows.length} shown</span></div></div>
        ${table}
      </section>`;
  }

  function bindInstancesHandlers() {
    const v = view();
    if (!v) return;
    v.onclick = async (e) => {
      const tab = e.target.closest('[data-inst-filter]');
      if (tab) {
        state.instanceFilter = tab.dataset.instFilter || 'all';
        drawInstances();
        return;
      }
      const launch = e.target.closest('[data-action="launch"]');
      if (launch) { openLaunchModalSafe(); return; }
      const btn = e.target.closest('[data-inst-action]');
      if (!btn || btn.disabled) return;
      const inst = (state.instances || []).find((i) => i.id === btn.dataset.id);
      if (!inst) return;
      const action = btn.dataset.instAction;
      if (action === 'terminal') {
        state.terminalPref = { node: 'linux', root: false, instanceId: inst.id, instanceName: inst.name };
        S.go('terminal');
        return;
      }
      if (action === 'logs') { openLogsModal(inst); return; }
      if (action === 'delete') {
        const isHostInst = inst.kind === 'host';
        const ok = await confirmDialog({
          title: `Delete instance "${inst.name}"?`,
          message: isHostInst
            ? 'Only the Stratos registration (host instance, gateway service and health check) is removed. The Colibri host process keeps running.'
            : `The ${OS_META[inst.node].label} ${inst.node === 'linux' ? 'container' : 'process'} is stopped and removed, along with any gateway service attached to it.`,
          detail: isHostInst ? 'Restart Stratos or use the AI models page to register it again.' : 'Volumes attached to the instance are kept — delete them separately in Storage if you no longer need the data.',
          confirmLabel: isHostInst ? 'Remove registration' : 'Delete instance', danger: true,
        });
        if (!ok) return;
        setBtnBusy(btn, true);
        try {
          await api(`/instances/${inst.id}`, { method: 'DELETE' });
          toast(`Instance "${inst.name}" deleted`, 'success');
          await viewInstances(true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(btn, false); }
        return;
      }
      if (!['start', 'stop', 'restart'].includes(action)) return;
      if (action !== 'start') {
        const verb = action === 'stop' ? 'Stop' : 'Restart';
        const ok = await confirmDialog({
          title: `${verb} instance "${inst.name}"?`,
          message: inst.kind === 'host'
            ? (action === 'stop'
              ? 'The Colibri host process is stopped (`coli stop`); its gateway service is paused until it is started again.'
              : 'The Colibri host process is restarted (`coli stop` + `coli start`). In-flight requests are interrupted.')
            : (action === 'stop'
              ? `The ${OS_META[inst.node].label} ${inst.node === 'linux' ? 'container' : 'process'} is stopped. Its gateway service will report the upstream as unavailable until it is started again.`
              : `The ${OS_META[inst.node].label} ${inst.node === 'linux' ? 'container' : 'process'} is restarted in place. In-flight requests are interrupted briefly.`),
          confirmLabel: `${verb} instance`, danger: action === 'stop',
        });
        if (!ok) return;
      }
      setBtnBusy(btn, true);
      try {
        await api(`/instances/${inst.id}/action`, { method: 'POST', body: { action } });
        toast(`${inst.name} ${action === 'stop' ? 'stopped' : action === 'restart' ? 'restarted' : 'started'}`, 'success');
        await viewInstances(true);
        if (action !== 'stop') {
          setTimeout(() => {
            if (state.route === 'instances' && !($('#modal-root') && $('#modal-root').innerHTML)) viewInstances(true).catch(() => {});
          }, 3600);
        }
      } catch (err) { toast(err.message, 'error'); setBtnBusy(btn, false); }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  async function viewInstances(soft = false) {
    if (state.route !== 'instances') return;
    if (!soft) { setLoading(); }
    try {
      const [a, b] = await Promise.all([api('/instances'), api('/subsystems')]);
      if (state.route !== 'instances') return;
      state.instances = a.instances || [];
      state.subsystems = b.subsystems || [];
      syncNav();
      drawInstances();
      bindInstancesHandlers();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  // ---------------------------------------------------------------------------
  // Services
  // ---------------------------------------------------------------------------

  function reachChip(svc, source) {
    const checks = svc.checks || {};
    const c = checks[source];
    const label = source === 'linux' ? 'Linux' : 'Windows';
    const srcName = source === 'linux' ? 'from Linux node' : 'from Windows node';
    if (!c) return `<span class="check-chip idle" title="${srcName}: not tested yet"><span class="dot"></span>${label} —</span>`;
    const tip = `${srcName}: ${c.detail || ''}${c.target_url ? ' · ' + c.target_url : ''}${c.at ? ' · ' + fmtFullDate(c.at) : ''}`;
    if (c.ok) {
      const ms = Number(c.latency_ms);
      const lat = ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.max(1, Math.round(ms))} ms`;
      return `<span class="check-chip ok" title="${esc(tip)}"><span class="dot"></span>${label} ${lat}</span>`;
    }
    return `<span class="check-chip fail" title="${esc(tip)}"><span class="dot"></span>${label} down</span>`;
  }

  function drawServices() {
    const v = view();
    if (!v) return;
    const svcs = state.services || [];
    const online = svcs.filter(serviceReachable).length;
    const linSvc = svcs.filter((s) => s.target_node === 'linux').length;
    const winSvc = svcs.filter((s) => s.target_node === 'windows').length;

    const table = svcs.length ? `<div class="table-wrap"><table class="data">
      <thead><tr><th>Service</th><th>Target &amp; upstream</th><th>Reachability</th><th>Gateway route</th><th class="actions">Actions</th></tr></thead>
      <tbody>${svcs.map((s) => {
        const fullGw = `${location.origin}${s.gateway_path}`;
        const sc = hexForSubsystem(s.subsystem_id);
        const targetOk = s.instance_status === 'running';
        return `<tr>
          <td><div class="cell-stack"><div class="cell-main">${esc(s.name)}</div><div class="cell-sub" style="white-space:nowrap"><span style="display:inline-block;width:7px;height:7px;border-radius:2px;background:${sc};margin-right:5px"></span>${esc(s.subsystem_name || '—')} · ${esc(s.id)} · ${esc(s.protocol || 'http')}</div></div></td>
          <td><div class="cell-stack"><div class="cell-main" style="display:flex;align-items:center;gap:6px;white-space:nowrap">${esc(s.instance_name || '—')}${osChip(s.target_node, 'sm')}</div><div class="cell-sub" style="white-space:nowrap"><span class="dot ${targetOk ? 'green' : 'amber'}" style="margin-right:4px"></span>${esc(s.instance_status || 'unknown')} · <span class="mono" title="${esc(s.upstream_url)}">${esc(s.upstream_url.replace(/^https?:\/\//, ''))}</span></div></div></td>
          <td><div class="check-chips">${reachChip(s, 'linux')}${reachChip(s, 'windows')}</div></td>
          <td><div class="cell-actions" style="justify-content:flex-start"><code class="mono" style="font-size:11.3px;color:var(--text-2);white-space:nowrap" title="${esc(fullGw)}">${esc(s.gateway_path)}</code><button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy="${esc(fullGw)}" title="Copy full gateway URL" aria-label="Copy gateway URL">${icon('copy')}</button><a class="btn btn-ghost btn-icon btn-sm" href="${esc(fullGw)}" target="_blank" rel="noopener" title="Open gateway route" aria-label="Open gateway route">${icon('external-link')}</a></div></td>
          <td class="actions"><div class="cell-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-svc-action="test" data-id="${esc(s.id)}" title="Probe from both Linux and Windows">${icon('zap')}Test</button>
            <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-svc-action="delete" data-id="${esc(s.id)}" title="Remove service" aria-label="Remove service">${icon('trash-2')}</button>
          </div></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>` : `<div class="empty">
        <div class="empty-ico">${icon('globe')}</div>
        <h3>No services published</h3>
        <p>Launch an instance with “Publish service through the gateway” turned on, or register an exposed instance manually. Routes are reachable at <code style="font-family:var(--mono);font-size:11.5px">/gw/&lt;subsystem&gt;/&lt;service&gt;/</code>.</p>
        <button type="button" class="btn btn-primary" data-action="register-service">${icon('link-2')}Register service</button>
      </div>`;

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Services</h1><p class="page-sub">Every published endpoint across Linux and Windows sits behind one HTTP gateway — and is probed from both operating systems.</p></div>
        <div class="page-actions">
          <button type="button" class="btn btn-secondary" data-action="register-service">${icon('link-2')}Register service</button>
          <button type="button" class="btn btn-primary" data-action="launch">${icon('plus')}Launch instance</button>
        </div>
      </div>
      <section class="card fabric-card">
        <div class="card-head">
          <div><div class="card-title">Service fabric</div><div class="card-sub">Linux workloads, Windows workloads and the unified Stratos gateway</div></div>
          <div class="fabric-stats">
            <span class="badge teal">${svcs.length} route${svcs.length === 1 ? '' : 's'}</span>
            <span class="badge ${online ? 'green' : 'gray'}"><span class="dot ${online ? 'green' : ''}"></span>${online} reachable</span>
            <span class="badge blue">${linSvc} Linux · ${winSvc} Windows</span>
          </div>
        </div>
        <div class="topo-body">${topologySVG(state.topology)}</div>
      </section>
      <section class="card">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Gateway routes</div><div class="card-sub">Auto-tested after registration · use the Test button to probe on demand</div></div></div>
        ${table}
      </section>`;

    v.onclick = async (e) => {
      const a = e.target.closest('[data-action]');
      if (a) {
        if (a.dataset.action === 'register-service') openRegisterServiceModal();
        else if (a.dataset.action === 'launch') openLaunchModalSafe();
        return;
      }
      const b = e.target.closest('[data-svc-action]');
      if (b) applyServicesAction(b.dataset.svcAction, b.dataset.id, b);
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  function applyServicesAction(action, id, btn) {
    if (action === 'delete') { deleteServiceFlow(id); return; }
    if (action === 'test') { testServiceFlow(id, btn); return; }
  }

  async function testServiceFlow(id, btn) {
    const svc = (state.services || []).find((s) => s.id === id);
    if (!svc) return;
    setBtnBusy(btn, true);
    try {
      const res = await api(`/services/${id}/test`, { method: 'POST', body: { source: 'both' } });
      const c = res.checks || {};
      const lOk = !!(c.linux && c.linux.ok), wOk = !!(c.windows && c.windows.ok);
      const fmt = (x) => x.latency_ms >= 1000 ? `${(x.latency_ms / 1000).toFixed(1)} s` : `${Math.max(1, Math.round(x.latency_ms))} ms`;
      let msg;
      if (lOk && wOk) msg = `Reachable from Linux (${fmt(c.linux)}) and Windows (${fmt(c.windows)})`;
      else if (lOk) msg = `Reachable from Linux (${fmt(c.linux)}) — Windows probe failed`;
      else if (wOk) msg = `Reachable from Windows (${fmt(c.windows)}) — Linux probe failed`;
      else msg = 'Unreachable from both Linux and Windows';
      toast(msg, (lOk || wOk) ? 'success' : 'error', 6000);
      await viewServices(true);
    } catch (err) { toast(err.message, 'error'); setBtnBusy(btn, false); }
  }

  async function deleteServiceFlow(id) {
    const svc = (state.services || []).find((s) => s.id === id);
    if (!svc) return;
    const ok = await confirmDialog({
      title: `Remove service "${svc.name}"?`,
      message: `The gateway route <code style="font-family:var(--mono);font-size:11.5px">${esc(svc.gateway_path)}</code> stops working immediately. The instance keeps running and stays published on its port.`,
      confirmLabel: 'Remove service', danger: true,
    });
    if (!ok) return;
    try {
      await api(`/services/${id}`, { method: 'DELETE' });
      toast(`Service "${svc.name}" removed`, 'success');
      await viewServices(true);
    } catch (err) { toast(err.message, 'error'); }
  }

  async function viewServices(soft = false) {
    if (state.route !== 'services') return;
    if (!soft) setLoading();
    try {
      const [a, b, c, d] = await Promise.all([api('/services'), api('/topology'), api('/subsystems'), api('/nodes')]);
      if (state.route !== 'services') return;
      state.services = a.services || [];
      state.topology = b;
      state.subsystems = c.subsystems || [];
      state.nodes = {};
      (d.nodes || []).forEach((n) => { state.nodes[n.id] = n; });
      syncNav();
      drawServices();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  // ---------------------------------------------------------------------------
  // Storage
  // ---------------------------------------------------------------------------

  async function viewStorage(soft = false) {
    if (state.route !== 'storage') return;
    if (!soft) setLoading();
    try {
      const [a, b] = await Promise.all([api('/volumes'), api('/subsystems')]);
      if (state.route !== 'storage') return;
      state.volumes = a.volumes || [];
      state.subsystems = b.subsystems || [];
      syncNav();
      drawStorage();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  function drawStorage() {
    const v = view();
    const vols = state.volumes || [];
    const attached = vols.filter((x) => x.attached_to).length;
    const rows = vols.map((x) => {
      const sc = hexForSubsystem(x.subsystem_id);
      const isDrive = x.driver === 'drive';
      const pathCell = isDrive
        ? `<code class="mono" style="font-size:11.3px;color:var(--text-2)" title="${esc(x.mountpoint || '')}">${esc(truncate(x.mountpoint || '—', 34))}</code> <button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy="${esc(x.mountpoint || '')}" title="Copy Linux path" aria-label="Copy Linux path">${icon('copy')}</button><div class="cell-sub mono" style="font-size:10.6px" title="${esc(x.windows_path || '')}">Win: ${esc(truncate(x.windows_path || '—', 34))}</div>`
        : `<code class="mono" style="font-size:11.3px;color:var(--text-2)" title="${esc(x.mountpoint || '')}">${esc(truncate(x.mountpoint || '—', 38))}</code> <button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy="${esc(x.mountpoint || '')}" title="Copy mountpoint" aria-label="Copy mountpoint">${icon('copy')}</button>`;
      return `<tr>
        <td><div class="cell-entity"><span class="file-ico">${icon('hard-drive')}</span><div class="cell-stack"><div class="cell-main">${esc(x.name)}</div><div class="cell-sub mono">${esc(x.id)}</div></div></div></td>
        <td><span style="display:inline-flex;align-items:center;gap:6px"><span style="width:8px;height:8px;border-radius:3px;background:${sc};flex:none"></span>${esc(x.subsystem_name || '—')}</span></td>
        <td>${osChip(x.node)}</td>
        <td><span class="badge ${x.driver === 'local' ? 'blue' : isDrive ? 'teal' : 'violet'}">${esc(x.driver)}</span></td>
        <td>${pathCell}</td>
        <td>${x.attached_to ? `<span class="badge amber">${icon('box')} ${esc(x.attached_to.name)}</span>` : '<span class="dim">Unattached</span>'}</td>
        <td style="color:var(--text-3);white-space:nowrap">${esc(fmtDate(x.created_at))}</td>
        <td class="actions"><div class="cell-actions">
          <button type="button" class="btn btn-ghost btn-icon btn-sm" data-vol-backup="${esc(x.id)}" ${isDrive ? 'disabled title="Shared drive volumes are not archived by Stratos backups"' : 'title="Back up now"'} aria-label="Back up volume">${icon('hard-drive')}</button>
          <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-vol-delete="${esc(x.id)}" ${x.attached_to ? 'disabled title="Detach by deleting the instance first"' : 'title="Delete volume"'} aria-label="Delete volume">${icon('trash-2')}</button>
        </div></td>
      </tr>`;
    }).join('');

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Storage</h1><p class="page-sub">Persistent volumes for Linux containers and Windows workloads — Docker volumes, Windows directories, and shared Windows drives.</p></div>
        <div class="page-actions"><button type="button" class="btn btn-primary" data-action="new-volume">${icon('plus')}Create volume</button></div>
      </div>
      <section class="card">
        <div class="toolbar">
          <div class="toolbar-left"><span class="badge gray">${vols.length} volume${vols.length === 1 ? '' : 's'}</span><span class="badge ${attached ? 'amber' : 'gray'}">${attached} attached</span><span class="badge blue">${vols.filter((x) => x.node === 'linux').length} Linux</span><span class="badge violet">${vols.filter((x) => x.node === 'windows').length} Windows</span><span class="badge teal">${vols.filter((x) => x.node === 'shared').length} Shared</span></div>
        </div>
        ${vols.length ? `<div class="table-wrap"><table class="data"><thead><tr><th>Volume</th><th>Subsystem</th><th>Node</th><th>Driver</th><th>Mountpoint</th><th>Attached to</th><th>Created</th><th class="actions"></th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="empty">
          <div class="empty-ico">${icon('hard-drive')}</div>
          <h3>No volumes yet</h3>
          <p>Create a Docker volume on Linux, a directory on Windows, or a shared volume on a mounted Windows drive (such as a 1 PB Tele2Drive at T:), then attach it to an instance at launch. Volumes live inside a subsystem and count against its volume quota.</p>
          <button type="button" class="btn btn-primary" data-action="new-volume">${icon('plus')}Create volume</button>
        </div>`}
      </section>
      <div class="hint" style="margin-top:14px">Docker volumes use the <span class="mono">local</span> driver; Windows volumes are plain directories under <span class="mono">C:\\ProgramData\\Stratos\\volumes</span>. Shared drive volumes create a folder at <span class="mono">&lt;drive&gt;:\\Stratos\\&lt;subsystem&gt;\\&lt;name&gt;</span> on the Windows drive and bind-mount it at <span class="mono">/mnt/&lt;drive&gt;/Stratos/…</span> for Linux containers. Deleting an instance never deletes its volumes; removing a shared-drive volume only removes the Stratos registration and keeps data on the drive.</div>`;

    v.onclick = async (e) => {
      const cv = e.target.closest('[data-action="new-volume"]');
      if (cv) { openCreateVolumeModal(); return; }
      const bk = e.target.closest('[data-vol-backup]');
      if (bk && !bk.disabled) {
        setBtnBusy(bk, true);
        try {
          const res = await api(`/volumes/${bk.dataset.volBackup}/backup`, { method: 'POST' });
          toast(`Backup created for "${res.volume_name}" (${fmtFileSizeShort(res.size_bytes)}) — manage it in Scheduler & backups`, 'success', 5200);
        } catch (err) { toast(err.message, 'error', 6000); }
        setBtnBusy(bk, false);
        return;
      }
      const del = e.target.closest('[data-vol-delete]');
      if (!del || del.disabled) return;
      const vol = (state.volumes || []).find((x) => x.id === del.dataset.volDelete);
      if (!vol) return;
      const isDriveVol = vol.driver === 'drive';
      const ok = await confirmDialog({
        title: `Delete volume "${vol.name}"?`,
        message: isDriveVol
          ? `This removes the Stratos registration for the shared-drive volume at <code style="font-family:var(--mono);font-size:11.5px">${esc(vol.windows_path || vol.mountpoint || vol.id)}</code>. Data already stored on the drive is left untouched.`
          : `This permanently removes the ${vol.node === 'linux' ? 'Docker volume' : 'Windows directory'} at <code style="font-family:var(--mono);font-size:11.5px">${esc(vol.mountpoint || vol.id)}</code> and all data inside it.`,
        confirmLabel: isDriveVol ? 'Remove registration' : 'Delete volume', danger: true,
      });
      if (!ok) return;
      setBtnBusy(del, true);
      try {
        await api(`/volumes/${vol.id}`, { method: 'DELETE' });
        toast(isDriveVol ? `Volume "${vol.name}" registration removed — data kept on drive` : `Volume "${vol.name}" deleted`, 'success');
        await viewStorage(true);
      } catch (err) { toast(err.message, 'error'); setBtnBusy(del, false); }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  async function openCreateVolumeModal() {
    const subs = state.subsystems || [];
    if (!subs.length) { toast('Create a subsystem first', 'info'); openSubsystemModal(); return; }
    let drives = [];
    try {
      const res = await api('/nodes/windows/drives');
      drives = res.drives || [];
    } catch (err) { drives = []; }
    if (!drives.length) drives = [{ letter: 'T', label: 'Windows drive T:', fs: '', total_gb: null }];
    let node = 'linux';
    const subOpts = subs.map((s) => `<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.id)} · ${s.usage.volumes || 0}/${s.quota_volumes} volumes</option>`).join('');
    const driveOpts = drives.map((d) => `<option value="${esc(d.letter || String(d.name || 'T').replace(':', ''))}">${esc(d.letter || String(d.name || 'T').replace(':', ''))}: ${esc(d.label || d.volume_name || 'Drive')} · ${esc(d.fs || 'disk')}${d.total_gb != null ? ' · ' + esc(fmtNum(d.total_gb, 0)) + ' GB' : ''}</option>`).join('');
    const body = `<form id="vol-form" autocomplete="off" novalidate>
      <div class="form-error" id="vol-error">${icon('triangle-alert')}<span></span></div>
      <div class="field"><label for="vol-sub">Subsystem</label><select class="input" id="vol-sub">${subOpts}</select></div>
      <div class="field"><label>Backend</label><div class="seg" id="vol-node"><button type="button" class="seg-btn active" data-node="linux">${icon('terminal')}Linux · Docker volume</button><button type="button" class="seg-btn win" data-node="windows">${icon('app-window')}Windows · directory</button><button type="button" class="seg-btn" data-node="shared">${icon('hard-drive')}Shared · Windows drive</button></div></div>
      <div class="field" id="vol-drive-wrap" style="display:none"><label for="vol-drive">Windows drive</label><select class="input input-mono" id="vol-drive">${driveOpts}</select><div class="hint">The drive must already be mounted on the Windows host (for example Tele2Drive at T:). Stratos mounts it into WSL at <span class="mono">/mnt/&lt;letter&gt;</span> automatically for Linux containers.</div></div>
      <div class="field"><label for="vol-name">Volume name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="vol-name" maxlength="30" placeholder="e.g. app-data" spellcheck="false" /></div>
      <div class="form-inline-note" id="vol-note"></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="vol-submit">${icon('plus')}Create volume</button></div>
    </form>`;
    openModal({
      title: 'Create volume', subtitle: 'Provision persistent storage inside a subsystem.',
      body,
      onMount(el) {
        const form = el.querySelector('#vol-form');
        const nameInput = el.querySelector('#vol-name');
        const note = el.querySelector('#vol-note');
        const errBox = el.querySelector('#vol-error');
        const submit = el.querySelector('#vol-submit');
        const driveWrap = el.querySelector('#vol-drive-wrap');
        const driveSel = el.querySelector('#vol-drive');
        const syncNote = () => {
          const sid = el.querySelector('#vol-sub').value;
          const name = nameInput.value.trim() || '<name>';
          const letter = (driveSel && driveSel.value) || 'T';
          if (node === 'shared') {
            note.innerHTML = `${icon('hard-drive')}<div>A folder is created at <b style="font-family:var(--mono);font-size:11.5px">${esc(letter)}:\\Stratos\\${esc(sid)}\\${esc(name)}</b> on the Windows drive, mounted for Linux at <b style="font-family:var(--mono);font-size:11.5px">/mnt/${esc(letter.toLowerCase())}/Stratos/${esc(sid)}/${esc(name)}</b>. Attach it to Linux containers (with a container mount path such as <b>/data</b>) or Windows processes (starts in the folder; path in <span class="mono">$env:STRATOS_VOLUME_PATH</span>).</div>`;
          } else if (node === 'linux') {
            note.innerHTML = `${icon('hard-drive')}<div>A Docker volume named <b style="font-family:var(--mono);font-size:11.5px">stratos-${esc(sid)}-${esc(name)}</b> is created on the Linux node. Attach it at launch with a mount path such as <b>/data</b>.</div>`;
          } else {
            note.innerHTML = `${icon('hard-drive')}<div>A directory is created on the Windows host at <b style="font-family:var(--mono);font-size:11.5px">C:\\ProgramData\\Stratos\\volumes\\vol-…</b>. Use its path in your PowerShell command.</div>`;
          }
        };
        el.querySelector('#vol-node').addEventListener('click', (e) => {
          const b = e.target.closest('[data-node]');
          if (!b) return;
          node = b.dataset.node;
          el.querySelectorAll('#vol-node .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
          if (driveWrap) driveWrap.style.display = node === 'shared' ? '' : 'none';
          syncNote();
        });
        if (driveSel) driveSel.addEventListener('change', syncNote);
        el.querySelector('#vol-sub').addEventListener('change', syncNote);
        nameInput.addEventListener('input', () => {
          nameInput.value = nameInput.value.toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9-]/g, '');
          syncNote();
        });
        syncNote();
        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          errBox.classList.remove('show');
          const name = nameInput.value.trim();
          if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(name)) { showFormError(errBox, 'Volume name must be 2–30 lowercase letters, numbers or hyphens.'); return; }
          setBtnBusy(submit, true);
          const payload = { subsystem_id: el.querySelector('#vol-sub').value, name, node };
          if (node === 'shared') payload.drive = (driveSel && driveSel.value) || 'T';
          try {
            await api('/volumes', { method: 'POST', body: payload });
            closeModal();
            toast(`Volume "${name}" created`, 'success');
            await refreshCurrent();
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
        setTimeout(() => nameInput.focus(), 40);
      },
    });
  }

  // ---------------------------------------------------------------------------
  // Node pages (Linux + Windows)
  // ---------------------------------------------------------------------------

  function nodeMetricCards(n, node) {
    const cpu = Number(n.cpu_pct || 0), mem = Number(n.mem_pct || 0), disk = Number(n.disk_pct || 0);
    return `<div class="metric-cards">
      <div class="card metric-card">
        <div class="mc-label">${icon('cpu')}CPU</div>
        <div class="mc-value">${fmtNum(cpu, 1)}<small>%</small></div>
        <div class="mc-bar"><div class="bar"><i style="width:${Math.min(100, cpu)}%;--bar-c:#5eead4"></i></div></div>
        <div class="mc-sub"><span>${n.cpu_count || '—'} logical cores</span>${n.load_avg && n.load_avg.length ? `<span class="mono">load ${esc(n.load_avg.join(' '))}</span>` : ''}</div>
      </div>
      <div class="card metric-card">
        <div class="mc-label">${icon('memory-stick')}Memory</div>
        <div class="mc-value">${fmtGb(n.mem_used_mb)}<small>/ ${fmtGb(n.mem_total_mb)} GB</small></div>
        <div class="mc-bar"><div class="bar"><i style="width:${Math.min(100, mem)}%;--bar-c:#a78bfa"></i></div></div>
        <div class="mc-sub"><span>${fmtNum(mem, 1)}% used</span><span>${fmtNum(n.mem_total_mb, 0)} MB total</span></div>
      </div>
      <div class="card metric-card">
        <div class="mc-label">${icon('hard-drive')}Disk</div>
        <div class="mc-value">${fmtNum(disk, 1)}<small>%</small></div>
        <div class="mc-bar"><div class="bar"><i style="width:${Math.min(100, disk)}%;--bar-c:#60a5fa"></i></div></div>
        <div class="mc-sub"><span>${fmtNum(n.disk_used_gb || 0, 1)} / ${fmtNum(n.disk_total_gb || 0, 1)} GB</span><span>${node === 'linux' ? '/' : 'C:'}</span></div>
      </div>
      <div class="card metric-card">
        <div class="mc-label">${icon('activity')}Processes</div>
        <div class="mc-value">${n.processes != null ? fmtNum(n.processes, 0) : '—'}</div>
        <div class="mc-bar"><div class="bar"><i style="width:${Math.min(100, (Number(n.processes) || 0) / 4)}%;--bar-c:#fbbf24"></i></div></div>
        <div class="mc-sub"><span>up ${fmtUptime(n.uptime_s)}</span>${node === 'windows' ? `<span>${n.services_running || 0}/${n.services_total || 0} services</span>` : `<span>systemd ${esc(n.systemd_state || '—')}</span>`}</div>
      </div>
    </div>`;
  }

  function nodeSystemInfo(n, node) {
    const ips = (n.ips || []).map((x) => `<span class="ip-chip" title="${esc(x.iface || '')}">${esc(x.ip)}</span>`).join(' ') || '<span class="dim">—</span>';
    const infoRows = [
      ['Hostname', esc(n.hostname || '—')],
      ['Operating system', esc(n.os || '—')],
      [node === 'windows' ? 'Build' : 'Kernel', esc(node === 'windows' ? (n.version || '—') : (n.kernel || n.version || '—'))],
      ['Architecture', esc(n.arch || '—')],
      ['Uptime', onlineSince(n)],
      ['Network addresses', `<div class="ip-chips">${ips}</div>`],
      ['Runtime', node === 'linux' ? (n.docker_version ? `Docker ${esc(n.docker_version)}` : '<span style="color:var(--amber)">Docker unavailable</span>') : 'Windows PowerShell via WSL interop'],
      [node === 'linux' ? 'Root helper' : 'Account', node === 'linux' ? (n.root_helper ? '<span class="badge green"><span class="dot green"></span>Available</span>' : '<span class="badge amber">Docker missing</span>') : '<span class="badge blue">Administrator</span>'],
    ].map(([k, v]) => `<div class="info-row"><span class="k">${k}</span><span class="v">${v}</span></div>`).join('');
    const disks = (n.disks || []).map((d) => `<div class="disk-row"><div class="disk-top"><span class="disk-name">${esc(d.name || d.mount || '—')} <span class="dim" style="font-family:var(--font);font-size:11px">${esc(d.fs || '')}</span></span><span class="disk-meta">${fmtNum(d.used_gb || 0, 1)} / ${fmtNum(d.total_gb || 0, 1)} GB · ${fmtNum(d.pct || 0, 1)}%</span></div><div class="bar thin"><i style="width:${Math.min(100, d.pct || 0)}%;--bar-c:${(d.pct || 0) > 88 ? '#fb7185' : '#60a5fa'}"></i></div></div>`).join('');
    return `<section class="card">
      <div class="card-head"><div><div class="card-title">System information</div><div class="card-sub">${node === 'linux' ? 'Host, runtime and storage on the Linux node' : 'Host, runtime and drives on the Windows node'}</div></div></div>
      <div class="card-body">
        <div class="info-rows node-info-rows">${infoRows}</div>
        <div class="form-section-label" style="margin-top:16px">Disks</div>
        ${disks || '<div class="dim" style="font-size:12.5px">No disk data</div>'}
      </div>
    </section>`;
  }

  function onlineSince(n) {
    if (!n) return '—';
    return `${fmtUptime(n.uptime_s)} <span class="dim" style="font-weight:400">(since ${esc(fmtDate(new Date(Date.now() - (Number(n.uptime_s) || 0) * 1000).toISOString()))})</span>`;
  }

  function serviceRowHTML(node, item) {
    const isL = node === 'linux';
    const key = isL ? item.unit : item.name;
    const name = isL ? item.unit : item.display_name || item.name;
    const sub = isL ? item.description || '' : item.name;
    const stateText = isL ? (item.state || item.active || '') : String(item.status || '');
    const s = stateText.toLowerCase();
    const dotCls = s === 'running' || s === 'active' ? 'green' : (s === 'failed' || s === 'error' ? 'red' : (s === 'activating' || s === 'starting' || s === 'stopping' ? 'amber' : ''));
    const active = s === 'running' || s === 'active';
    const search = `${name} ${sub} ${stateText} ${isL ? '' : (item.start_type || '')}`.toLowerCase();
    return `<tr data-svc-row data-search="${esc(search)}">
      <td><span class="svc-dot-label"><span class="dot ${dotCls}"></span><span class="state-${esc(s)}" style="font-size:12.2px;font-weight:550;text-transform:capitalize">${esc(stateText || 'unknown')}</span></span></td>
      <td><div class="cell-stack"><div class="cell-main" style="font-size:12.6px">${esc(name)}</div><div class="cell-sub ${isL ? '' : 'mono'}">${esc(sub)}</div></div></td>
      ${isL ? `<td style="max-width:430px;color:var(--text-3);font-size:12px;font-weight:400">${esc(truncate(item.description || '—', 68))}</td>` : `<td style="color:var(--text-3);font-size:12px">${esc(item.start_type || '—')}</td>`}
      <td class="actions"><div class="cell-actions">
        ${active ? `<button type="button" class="btn btn-ghost btn-icon btn-sm" data-node-action="${isL ? 'systemd' : 'winsvc'}" data-svc-act="restart" data-key="${esc(key)}" title="Restart" aria-label="Restart">${icon('rotate-cw')}</button><button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-node-action="${isL ? 'systemd' : 'winsvc'}" data-svc-act="stop" data-key="${esc(key)}" title="Stop" aria-label="Stop">${icon('square')}</button>` : `<button type="button" class="btn btn-ghost btn-icon btn-sm" data-node-action="${isL ? 'systemd' : 'winsvc'}" data-svc-act="start" data-key="${esc(key)}" title="Start" aria-label="Start">${icon('play')}</button>`}
      </div></td>
    </tr>`;
  }

  function applyNodeServiceFilter(node) {
    const v = view();
    if (!v) return;
    const q = String((state.serviceFilter && state.serviceFilter[node]) || '').trim().toLowerCase();
    const rows = $$('[data-svc-row]', v);
    let shown = 0;
    rows.forEach((r) => {
      const match = !q || (r.dataset.search || '').includes(q);
      r.classList.toggle('hidden', !match);
      if (match) shown += 1;
    });
    const empty = $('#node-svc-nomatch');
    if (empty) empty.classList.toggle('hidden', shown > 0 || rows.length === 0);
    const count = $('#node-svc-shown');
    if (count) count.textContent = `${shown} of ${rows.length}`;
  }

  const NODE_TABS = [
    ['overview', 'Overview', 'layout-dashboard'],
    ['services', 'Services', 'settings'],
    ['network', 'Network & firewall', 'network'],
    ['automation', 'Automation', 'clock'],
    ['maintenance', 'Maintenance', 'hard-drive'],
  ];

  function nodeTabLabels(node) {
    const isL = node === 'linux';
    return {
      overview: 'Overview', services: isL ? 'Systemd services' : 'Windows services', network: 'Network & firewall',
      automation: isL ? 'Systemd timers & cron' : 'Scheduled tasks', maintenance: isL ? 'Updates, disk & users' : 'Events & maintenance',
    };
  }

  function nodeLoadingCard(label) {
    return `<section class="card"><div class="view-loading" style="padding:70px 20px"><div class="loader-ring"></div><span>Loading ${esc(label)}…</span></div></section>`;
  }

  function nodeExtraErrorCard(node, tab, msg) {
    return `<section class="card"><div class="empty sm"><div class="empty-ico">${icon('triangle-alert')}</div><h3>Could not load this data</h3><p>${esc(msg || 'The request failed.')}</p><button type="button" class="btn btn-secondary btn-sm" data-node-action="retry-tab" data-tab="${esc(tab)}">${icon('refresh-cw')}Try again</button></div></section>`;
  }

  async function fetchNodeTab(node, tab) {
    const isL = node === 'linux';
    let data;
    if (tab === 'network') {
      if (isL) {
        const [ports, fw] = await Promise.all([api('/nodes/linux/ports'), api('/nodes/linux/firewall')]);
        data = { ports: ports.ports || [], portsInfo: ports, firewall: fw };
      } else {
        const [ports, fw] = await Promise.all([api('/nodes/windows/ports'), api('/nodes/windows/firewall')]);
        data = { ports: ports.ports || [], portsInfo: ports, firewall: fw };
      }
    } else if (tab === 'automation') {
      data = isL ? await api('/nodes/linux/automation') : await api('/nodes/windows/tasks');
    } else if (tab === 'maintenance') {
      if (isL) {
        const diskPath = state.diskPath && state.diskPath[node];
        const diskUrl = '/nodes/linux/disk?refresh=false' + (diskPath ? `&path=${encodeURIComponent(diskPath)}` : '');
        const [updates, users, disk] = await Promise.all([
          api('/nodes/linux/updates'), api('/nodes/linux/users'), api(diskUrl),
        ]);
        data = { updates, users: users.users || [], disk };
      } else {
        const f = state.winEventFilter || { log: 'System', level: 'error' };
        const [events, startup, updates] = await Promise.all([
          api(`/nodes/windows/events?log=${encodeURIComponent(f.log)}&level=${encodeURIComponent(f.level)}&limit=40`),
          api('/nodes/windows/startup'), api('/nodes/windows/updates'),
        ]);
        data = { events, startup, updates };
      }
    } else {
      return null;
    }
    state.nodeExtra = state.nodeExtra || {};
    state.nodeExtra[node] = state.nodeExtra[node] || {};
    state.nodeExtra[node][tab] = { data, ts: Date.now() };
    return data;
  }

  async function ensureNodeTab(node, tab, force = false) {
    if (!tab || tab === 'overview' || tab === 'services') return;
    state.nodeExtra = state.nodeExtra || {};
    state.nodeExtra[node] = state.nodeExtra[node] || {};
    if (force) delete state.nodeExtra[node][tab];
    const cached = state.nodeExtra[node][tab];
    if (cached && Date.now() - cached.ts < 25000) return;
    if (!cached) drawNode(node); // show loading placeholder
    try {
      await fetchNodeTab(node, tab);
      if (state.route === 'node/' + node && (state.nodeTab[node] || 'overview') === tab) drawNode(node);
    } catch (err) {
      state.nodeExtra[node][tab] = { data: null, ts: 0, error: err.message };
      if (state.route === 'node/' + node && (state.nodeTab[node] || 'overview') === tab) drawNode(node);
      toast(err.message, 'error');
    }
  }

  async function loadNodeServices(node, quiet = false) {
    const isL = node === 'linux';
    const cache = (state.nodeCache || {})[node];
    if (!cache) return;
    if (!quiet && cache.units && cache.units.length && Date.now() - (cache.svcAt || 0) < 15000) return;
    try {
      if (isL) {
        const res = await api('/nodes/linux/systemd');
        cache.units = res.units || [];
        cache.systemdState = res.state || cache.systemdState || '';
      } else {
        const res = await api('/nodes/windows/services');
        cache.units = res.services || [];
      }
      cache.svcAt = Date.now();
      if (state.route === 'node/' + node && state.nodeTab[node] === 'services') drawNode(node);
    } catch (err) {
      if (!quiet) toast(err.message, 'error');
    }
  }

  async function activateNodeTab(node, tab) {
    if (!NODE_TABS.some((t) => t[0] === tab)) tab = 'overview';
    state.nodeTab[node] = tab;
    drawNode(node);
    if (tab === 'overview') {
      try { await viewNode(node, true); } catch (e) { /* ignore */ }
    } else if (tab === 'services') {
      await loadNodeServices(node, false);
    } else {
      await ensureNodeTab(node, tab);
    }
  }

  async function reloadNodeExtra(node, tab) {
    await ensureNodeTab(node, tab, true);
  }

  function portsCardHTML(node, data) {
    const info = data.portsInfo || {};
    const ports = data.ports || [];
    const rows = ports.map((p) => `<tr>
      <td><span class="mono" style="font-size:12.5px;color:var(--text)">:${p.port}</span></td>
      <td><span class="mono" style="font-size:11.8px;color:var(--text-2)">${esc(p.address)}</span></td>
      <td><span class="cell-main" style="font-size:12.5px">${esc(p.process || '—')}</span></td>
      <td class="mono" style="font-size:11.8px;color:var(--text-3)">${p.pid != null ? p.pid : '—'}</td>
      <td><span class="badge ${p.exposure === 'all interfaces' ? 'amber' : p.exposure === 'loopback' ? 'green' : 'gray'}">${esc(p.exposure || '—')}</span></td>
    </tr>`).join('');
    return `<section class="card" style="margin-bottom:14px">
      <div class="card-head"><div><div class="card-title">Listening ports</div><div class="card-sub">${ports.length} socket${ports.length === 1 ? '' : 's'} bound · source: ${esc(info.source || (node === 'linux' ? 'ss' : 'Get-NetTCPConnection'))}</div></div><span class="badge ${ports.some((p) => p.exposure === 'all interfaces') ? 'amber' : 'green'}">${ports.length} listening</span></div>
      ${info.error ? `<div class="card-body"><div class="notice danger" style="margin:0">${icon('triangle-alert')}<div>${esc(info.error)}</div></div></div>` : ports.length ? `<div class="table-wrap" style="margin-top:14px"><table class="data"><thead><tr><th>Port</th><th>Bind address</th><th>Process</th><th>PID</th><th>Exposure</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('network')}</div><h3>No listening TCP sockets</h3><p>Nothing is bound right now.</p></div>`}
    </section>`;
  }

  function linuxFirewallCardHTML(fw) {
    const active = !!fw.active;
    const rules = fw.rules || [];
    return `<section class="card" style="margin-bottom:14px">
      <div class="card-head"><div><div class="card-title">Firewall <span class="badge ${active ? 'green' : 'amber'}" style="margin-left:4px"><span class="dot ${active ? 'green' : 'amber'}"></span>${esc(fw.status || (active ? 'Active' : 'Inactive'))}</span></div><div class="card-sub">Read-only view from <span class="mono">${esc(fw.tool || 'ufw')}</span> via the root helper · edit rules in Terminal as root</div></div><span class="badge gray">${rules.length} rule${rules.length === 1 ? '' : 's'}</span></div>
      ${(fw.meta || []).length || rules.length ? `<div class="card-body" style="padding-top:14px">
        ${(fw.meta || []).length ? `<div class="fw-meta">${fw.meta.map((m) => `<span class="bp-chip">${esc(m)}</span>`).join('')}</div>` : ''}
        ${rules.length ? `<div class="fw-list" style="margin-top:12px">${rules.map((r) => `<div class="fw-row mono">${esc(r)}</div>`).join('')}</div>` : '<div class="hint" style="margin-top:10px">No rules are configured.</div>'}
      </div>` : `<div class="empty sm"><div class="empty-ico">${icon('shield-check')}</div><h3>No firewall rules found</h3><p>${esc(fw.tool === 'ufw' ? 'ufw reports no rules.' : 'No firewall data is available.')}</p></div>`}
    </section>`;
  }

  function winFirewallCardHTML(fw) {
    const profiles = fw.profiles || [];
    const rules = fw.rules || [];
    const profileHtml = profiles.map((p) => `<div class="fw-profile ${p.enabled ? 'on' : 'off'}"><div class="fw-profile-top"><span class="cell-main" style="font-size:13px">${esc(p.name)}</span><span class="badge ${p.enabled ? 'green' : 'red'}"><span class="dot ${p.enabled ? 'green' : 'red'}"></span>${p.enabled ? 'On' : 'Off'}</span></div><div class="cell-sub">Inbound default: <b>${esc(p.inbound || '—')}</b> · Outbound: ${esc(p.outbound || '—')}</div></div>`).join('');
    const rows = rules.map((r) => `<tr data-fw-row data-search="${esc((r.display_name + ' ' + r.name + ' ' + r.action + ' ' + r.profile).toLowerCase())}">
      <td><div class="cell-stack"><div class="cell-main" style="font-size:12.6px;max-width:330px;white-space:normal">${esc(r.display_name || r.name)}</div><div class="cell-sub mono">${esc(r.name)}</div></div></td>
      <td><span class="badge ${r.action === 'Allow' ? 'green' : r.action === 'Block' ? 'red' : 'gray'}">${esc(r.action || '—')}</span></td>
      <td><span class="cell-sub" style="white-space:normal;max-width:170px">${esc(r.profile || '—')}</span></td>
      <td><span class="badge ${r.enabled ? 'green' : 'gray'}"><span class="dot ${r.enabled ? 'green' : ''}"></span>${r.enabled ? 'Enabled' : 'Disabled'}</span></td>
      <td class="actions"><button type="button" class="btn btn-ghost btn-sm" data-node-action="winfw" data-name="${esc(r.name)}" data-fw-act="${r.enabled ? 'disable' : 'enable'}">${icon('power')}${r.enabled ? 'Disable' : 'Enable'}</button></td>
    </tr>`).join('');
    return `<section class="card" style="margin-bottom:14px">
      <div class="card-head"><div><div class="card-title">Windows Firewall</div><div class="card-sub">Profiles and inbound rules · changes apply immediately with Administrator rights</div></div>${fw.error ? '' : `<div class="search-box">${icon('search')}<input id="winfw-search" placeholder="Filter ${rules.length} rules…" autocomplete="off" spellcheck="false" /></div>`}</div>
      ${fw.error ? `<div class="card-body"><div class="notice danger" style="margin:0">${icon('triangle-alert')}<div>${esc(fw.error)}</div></div></div>` : `<div class="card-body" style="padding-bottom:8px"><div class="fw-profiles">${profileHtml}</div></div>
        <div class="table-wrap svc-scroll" style="max-height:400px"><table class="data"><thead><tr><th>Rule</th><th>Action</th><th>Profile</th><th>State</th><th class="actions">Toggle</th></tr></thead><tbody>${rows}</tbody></table></div>
        <div class="filter-empty hidden" id="winfw-nomatch">No firewall rules match your filter.</div>`}
    </section>`;
  }

  function networkTabHTML(node, data) {
    const fw = data.firewall || {};
    return portsCardHTML(node, data) + (node === 'linux' ? linuxFirewallCardHTML(fw) : winFirewallCardHTML(fw));
  }

  function linuxAutomationHTML(data) {
    const timers = data.timers || [], cron = data.cron || [];
    const timerRows = timers.map((t) => `<tr>
      <td><span class="svc-unit">${esc(t.unit)}</span></td>
      <td><span class="mono" style="font-size:11.5px;color:var(--text-2)">${esc(t.activates)}</span></td>
      <td style="font-size:12px;color:var(--text-2);white-space:nowrap">${esc(t.next || '—')}</td>
      <td><span class="badge teal">${esc(t.left || '—')}</span></td>
      <td style="font-size:12px;color:var(--text-2);white-space:nowrap">${esc(t.last || '—')}</td>
      <td style="font-size:12px;color:var(--text-3);white-space:nowrap">${esc(t.passed || '—')}</td>
    </tr>`).join('');
    const cronRows = cron.map((c) => `<tr>
      <td><span class="badge ${c.source.startsWith('/etc/cron.d') || c.source === '/etc/crontab' ? 'blue' : 'violet'}">${esc(c.source === '/etc/crontab' ? 'crontab' : c.source.startsWith('/etc/cron.d') ? 'cron.d' : 'user crontab')}</span><div class="cell-sub mono">${esc(c.user)}</div></td>
      <td><span class="mono" style="font-size:11.6px;color:var(--text);white-space:nowrap">${esc(c.schedule)}</span><div class="cell-sub">${esc(cronHuman(c.schedule))}</div></td>
      <td><div class="proc-cmd" style="max-width:620px;font-size:11.6px" title="${esc(c.command)}">${esc(c.command)}</div></td>
    </tr>`).join('');
    return `<div class="notice info">${icon('clock')}<div class="grow"><b>Read-only overview.</b> Systemd timers run through the privileged helper; cron entries come from <span class="mono">/etc/crontab</span>, <span class="mono">/etc/cron.d</span> and user crontabs. Use the Terminal (root shell) to edit them; use <b>Scheduler &amp; backups</b> to run Stratos-native jobs.</div></div>
      <section class="card" style="margin-bottom:14px">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Systemd timers</div><div class="card-sub">${timers.length} timer${timers.length === 1 ? '' : 's'} known to systemd</div></div></div>
        ${timers.length ? `<div class="table-wrap"><table class="data"><thead><tr><th>Timer</th><th>Activates</th><th>Next</th><th>In</th><th>Last</th><th>Passed</th></tr></thead><tbody>${timerRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('clock')}</div><h3>No systemd timers</h3><p>This host has no timers loaded.</p></div>`}
      </section>
      <section class="card">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Cron entries</div><div class="card-sub">${cron.length} entr${cron.length === 1 ? 'y' : 'ies'} from system and user crontabs</div></div></div>
        ${cron.length ? `<div class="table-wrap svc-scroll"><table class="data"><thead><tr><th>Source / user</th><th>Schedule</th><th>Command</th></tr></thead><tbody>${cronRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('file-text')}</div><h3>No cron entries</h3><p>No system or user crontabs define jobs.</p></div>`}
      </section>`;
  }

  function winTasksHTML(data) {
    const tasks = data.tasks || [];
    const rows = tasks.map((t) => {
      const st = String(t.state || '').toLowerCase();
      const badge = st === 'running' ? 'green' : st === 'ready' ? 'blue' : st === 'disabled' ? 'gray' : st === 'queued' ? 'amber' : 'gray';
      return `<tr data-task-row data-search="${esc((t.name + ' ' + t.path + ' ' + t.state + ' ' + (t.description || '') + ' ' + (t.author || '')).toLowerCase())}">
        <td><div class="cell-stack"><div class="cell-main" style="font-size:12.6px">${esc(t.name)}</div><div class="cell-sub mono">${esc(t.path)}</div></div></td>
        <td><span class="badge ${badge}"><span class="dot ${badge === 'gray' ? '' : badge} ${st === 'running' ? 'pulse' : ''}"></span>${esc(t.state || 'Unknown')}</span></td>
        <td><div class="cell-sub" style="max-width:360px;white-space:normal">${esc(truncate(t.description || '—', 110))}${t.author ? `<div class="dim" style="margin-top:2px;font-size:11px">Author: ${esc(t.author)}</div>` : ''}</div></td>
        <td class="actions"><div class="cell-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-node-action="wintask" data-task-act="run" data-path="${esc(t.path)}" data-name="${esc(t.name)}" title="Run this task now">${icon('play')}Run</button>
          <button type="button" class="btn btn-ghost btn-icon btn-sm" data-node-action="wintask" data-task-act="${st === 'disabled' ? 'enable' : 'disable'}" data-path="${esc(t.path)}" data-name="${esc(t.name)}" title="${st === 'disabled' ? 'Enable task' : 'Disable task'}" aria-label="${st === 'disabled' ? 'Enable task' : 'Disable task'}">${icon('power')}</button>
        </div></td>
      </tr>`;
    }).join('');
    return `<div class="notice info">${icon('clock')}<div class="grow"><b>Task Scheduler.</b> Run, enable or disable any Windows scheduled task with Administrator rights. Changes are applied to the real Windows Task Scheduler immediately.</div></div>
      <section class="card">
        <div class="card-head"><div><div class="card-title">Scheduled tasks <span class="badge gray" style="margin-left:4px">${tasks.length}</span></div><div class="card-sub">${tasks.filter((t) => String(t.state).toLowerCase() === 'ready').length} ready · ${tasks.filter((t) => String(t.state).toLowerCase() === 'running').length} running · ${tasks.filter((t) => String(t.state).toLowerCase() === 'disabled').length} disabled</div></div><div class="search-box">${icon('search')}<input id="win-task-search" placeholder="Filter ${tasks.length} tasks…" autocomplete="off" spellcheck="false" /></div></div>
        ${data.error ? `<div class="card-body"><div class="notice danger" style="margin:0">${icon('triangle-alert')}<div>${esc(data.error)}</div></div></div>` : tasks.length ? `<div class="table-wrap svc-scroll" style="margin-top:14px;max-height:560px"><table class="data"><thead><tr><th>Task</th><th>State</th><th>Description</th><th class="actions">Actions</th></tr></thead><tbody>${rows}</tbody></table></div><div class="filter-empty hidden" id="win-task-nomatch">No scheduled tasks match your filter.</div>` : `<div class="empty sm"><div class="empty-ico">${icon('clock')}</div><h3>No scheduled tasks</h3><p>The Task Scheduler returned no tasks.</p></div>`}
      </section>`;
  }

  function diskUsageCardHTML(node, disk) {
    const entries = (disk && disk.entries) || [];
    const total = (disk && disk.total_bytes) || 0;
    const rows = entries.map((e) => `<div class="disk-usage-row">
      <div class="disk-usage-top"><span class="cell-main" style="font-size:12.6px">${esc(e.name)}</span><span class="mono" style="font-size:11.8px;color:var(--text-2)">${fmtFileSizeShort(e.bytes)} · ${e.pct}%</span></div>
      <div class="cell-sub mono" style="margin-bottom:5px">${esc(e.path)}</div>
      <div class="bar thin"><i style="width:${Math.max(1, Math.min(100, e.pct))}%;--bar-c:${e.pct > 60 ? '#fbbf24' : '#5eead4'}"></i></div>
    </div>`).join('');
    const presets = ['/home', '/var', '/tmp', '/'];
    return `<section class="card" style="margin-bottom:14px">
      <div class="card-head"><div><div class="card-title">Disk usage analyzer</div><div class="card-sub">Top-level folder sizes on the Linux filesystem (du -x --max-depth=1 via root helper)</div></div><span class="badge teal">${total ? fmtFileSizeShort(total) : '—'} total</span></div>
      <div class="card-body" style="padding-bottom:10px">
        <div class="inline-row" style="margin-bottom:10px">
          <input class="input input-mono" id="disk-path-input" value="${esc((state.diskPath && state.diskPath[node]) || (disk && disk.path) || '')}" placeholder="Server home directory (default)" spellcheck="false" style="flex:1;min-width:220px" />
          <button type="button" class="btn btn-secondary" id="disk-analyze-btn" data-node-action="disk-analyze">${icon('search')}Analyze</button>
        </div>
        <div class="cron-presets" style="margin-bottom:8px">${presets.map((p) => `<button type="button" class="cron-preset" data-disk-preset="${esc(p)}">${esc(p)}</button>`).join('')}</div>
        ${disk && disk.error ? `<div class="notice warn" style="margin:10px 0 0">${icon('triangle-alert')}<div>${esc(disk.error)}</div></div>` : ''}
        ${entries.length ? `<div class="disk-usage-list">${rows}</div>` : (!disk || !disk.error ? '<div class="hint" style="margin-top:10px">No sub-folders found for this path.</div>' : '')}
        ${disk && disk.child_count > entries.length ? `<div class="hint" style="margin-top:10px">Showing top ${entries.length} of ${disk.child_count} sub-folders.</div>` : ''}
      </div>
    </section>`;
  }

  function linuxMaintenanceHTML(node, data) {
    const updates = data.updates || {}, users = data.users || [], disk = data.disk || {};
    const upList = updates.updates || [];
    const updRows = upList.slice(0, 60).map((u) => `<tr>
      <td><span class="cell-main mono" style="font-size:12px">${esc(u.name)}</span><div class="cell-sub">${u.arch || ''}</div></td>
      <td><span class="mono" style="font-size:11.5px;color:var(--text-2)">${esc(u.current || '—')} → ${esc(u.version || '—')}</span></td>
      <td><span class="badge ${u.security ? 'red' : 'gray'}">${esc(u.repo || '—')}</span></td>
      <td>${u.security ? `<span class="badge red">${icon('shield-check')}Security</span>` : '<span class="dim">—</span>'}</td>
    </tr>`).join('');
    const userRows = users.map((u) => `<tr>
      <td><div class="cell-entity"><span class="file-ico">&nbsp;${icon('user')}</span><div class="cell-stack"><div class="cell-main" style="font-size:12.6px">${esc(u.username)}</div><div class="cell-sub">${esc(u.gecos || (u.uid === 0 ? 'root' : 'user'))}</div></div></div></td>
      <td class="mono" style="font-size:12px">${u.uid}</td>
      <td><div class="cell-actions" style="justify-content:flex-start;flex-wrap:wrap;gap:4px">${u.sudo ? '<span class="badge amber">sudo</span>' : ''}${u.docker ? '<span class="badge blue">docker</span>' : ''}${u.uid === 0 ? '<span class="badge red">root</span>' : ''}<span class="badge gray" title="All groups: ${esc((u.groups || []).join(', '))}">${(u.groups || []).length} groups</span></div></td>
      <td><span class="mono" style="font-size:11.5px;color:var(--text-2)">${esc(u.shell || '—')}</span></td>
      <td><span class="mono" style="font-size:11.5px;color:var(--text-2)">${esc(u.home || '—')}</span></td>
      <td>${u.ssh_keys ? `<span class="badge teal">${icon('key-round')}${u.ssh_keys} key${u.ssh_keys === 1 ? '' : 's'}</span>` : '<span class="dim">No keys</span>'}</td>
    </tr>`).join('');
    return `
      <section class="card" style="margin-bottom:14px">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Package updates <span class="badge ${updates.count ? (updates.security_count ? 'red' : 'amber') : 'green'}" style="margin-left:4px">${updates.count || 0} upgradable</span>${updates.security_count ? `<span class="badge red" style="margin-left:4px">${updates.security_count} security</span>` : ''}${updates.reboot_required ? '<span class="badge amber" style="margin-left:4px">Reboot required</span>' : ''}</div><div class="card-sub">${esc(updates.note || 'Based on the apt cache.')} Read-only — apply upgrades in the Terminal (root shell): <span class="mono">apt update &amp;&amp; apt upgrade</span>.</div></div></div>
        ${updates.error ? `<div class="card-body"><div class="notice danger" style="margin:0">${icon('triangle-alert')}<div>${esc(updates.error)}</div></div></div>` : upList.length ? `<div class="table-wrap svc-scroll"><table class="data"><thead><tr><th>Package</th><th>Current → available</th><th>Repository</th><th>Flag</th></tr></thead><tbody>${updRows}</tbody></table></div>${upList.length > 60 ? `<div class="filter-empty">Showing first 60 of ${upList.length} upgradable packages.</div>` : ''}` : `<div class="empty sm"><div class="empty-ico">${icon('circle-check')}</div><h3>Everything is up to date</h3><p>No upgradable packages were found in the local apt cache.</p></div>`}
      </section>
      ${diskUsageCardHTML(node, disk)}
      <section class="card">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Users &amp; SSH keys <span class="badge gray" style="margin-left:4px">${users.length}</span></div><div class="card-sub">Accounts with a login shell plus root, their groups and authorized_keys counts — read-only</div></div></div>
        ${userRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>User</th><th>UID</th><th>Privileges</th><th>Shell</th><th>Home</th><th>SSH keys</th></tr></thead><tbody>${userRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('user')}</div><h3>No users found</h3><p>Could not read account information.</p></div>`}
      </section>`;
  }

  function winMaintenanceHTML(node, data) {
    const ev = data.events || {}, startup = data.startup || {}, updates = data.updates || {};
    const f = state.winEventFilter || { log: 'System', level: 'error' };
    const evRows = (ev.events || []).map((e) => {
      const lvl = String(e.level || '').toLowerCase();
      const cls = lvl === 'critical' ? 'red' : lvl === 'error' ? 'red' : 'amber';
      return `<tr>
        <td style="white-space:nowrap;font-size:12px;color:var(--text-2)">${esc(fmtDate(e.time))}<div class="cell-sub" title="${esc(fmtFullDate(e.time))}">${esc(timeAgo(e.time))}</div></td>
        <td><span class="badge ${cls}">${esc(e.level || '—')}</span></td>
        <td><div class="cell-stack"><div class="cell-main" style="font-size:12.3px">${esc(e.provider || '—')}</div><div class="cell-sub mono">Event ID ${e.id}</div></div></td>
        <td><div class="event-msg" title="${esc(e.message || '')}">${esc(e.message || '—')}</div></td>
      </tr>`;
    }).join('');
    const startRows = (startup.items || []).map((it) => `<tr>
      <td><span class="cell-main" style="font-size:12.5px">${esc(it.name || '—')}</span></td>
      <td><div class="proc-cmd" style="max-width:260px" title="${esc(it.command || '')}">${esc(it.command || '—')}</div></td>
      <td><span class="cell-sub" style="white-space:normal;max-width:150px" title="${esc(it.location || '')}">${esc(truncate(it.user || it.location || '—', 32))}</span></td>
    </tr>`).join('');
    const updRows = (updates.updates || []).map((u) => `<tr>
      <td><span class="mono" style="font-size:12px;color:var(--text)">${esc(u.id || '—')}</span></td>
      <td><div class="cell-main" style="font-size:12.4px">${esc(u.description || '—')}</div><div class="cell-sub">${esc(u.installed_by || '')}</div></td>
      <td style="white-space:nowrap;font-size:12px;color:var(--text-2)">${esc(u.installed_on || '—')}</td>
    </tr>`).join('');
    return `
      <section class="card" style="margin-bottom:14px">
        <div class="card-head"><div><div class="card-title">Event Viewer</div><div class="card-sub">Most recent errors and warnings — change the log or level to query Windows Event Log live</div></div>
          <div class="inline-row" style="flex:none">
            <select class="input" id="win-events-log" style="width:150px;height:34px" aria-label="Event log"><option value="System" ${f.log === 'System' ? 'selected' : ''}>System log</option><option value="Application" ${f.log === 'Application' ? 'selected' : ''}>Application log</option></select>
            <select class="input" id="win-events-level" style="width:190px;height:34px" aria-label="Event level"><option value="error" ${f.level === 'error' ? 'selected' : ''}>Errors only</option><option value="warn" ${f.level === 'warn' ? 'selected' : ''}>Errors + warnings</option></select>
          </div>
        </div>
        ${ev.error ? `<div class="card-body"><div class="notice danger" style="margin:0">${icon('triangle-alert')}<div>${esc(ev.error)}</div></div></div>` : evRows ? `<div class="table-wrap svc-scroll" style="margin-top:14px;max-height:420px"><table class="data"><thead><tr><th>Time</th><th>Level</th><th>Source</th><th>Message</th></tr></thead><tbody>${evRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('circle-check')}</div><h3>No matching events</h3><p>The ${esc(f.log)} log has no ${f.level === 'error' ? 'errors' : 'errors or warnings'} in the available history.</p></div>`}
      </section>
      <div class="grid-half">
        <section class="card">
          <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Startup programs <span class="badge gray" style="margin-left:4px">${(startup.items || []).length}</span></div><div class="card-sub">Registry Run keys and Startup folders (Win32_StartupCommand) — read-only</div></div></div>
          ${startup.error ? `<div class="card-body"><div class="notice danger" style="margin:0">${icon('triangle-alert')}<div>${esc(startup.error)}</div></div></div>` : startRows ? `<div class="table-wrap svc-scroll" style="max-height:330px"><table class="data"><thead><tr><th>Name</th><th>Command</th><th>User / location</th></tr></thead><tbody>${startRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('circle-check')}</div><h3>No startup entries</h3><p>Nothing is registered to start automatically.</p></div>`}
        </section>
        <section class="card">
          <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Installed updates <span class="badge gray" style="margin-left:4px">${updates.total || 0}</span></div><div class="card-sub">${esc(updates.note || 'Recent hotfixes installed on Windows.')}</div></div></div>
          ${updates.error ? `<div class="card-body"><div class="notice danger" style="margin:0">${icon('triangle-alert')}<div>${esc(updates.error)}</div></div></div>` : updRows ? `<div class="table-wrap svc-scroll" style="max-height:330px"><table class="data"><thead><tr><th>Hotfix</th><th>Description</th><th>Installed</th></tr></thead><tbody>${updRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('shield-check')}</div><h3>No hotfixes reported</h3><p>Get-HotFix returned no installed updates.</p></div>`}
        </section>
      </div>`;
  }

  function applyWinFwFilter() {
    const inp = $('#winfw-search'); if (!inp) return;
    const q = inp.value.trim().toLowerCase(); let shown = 0;
    $$('[data-fw-row]', view()).forEach((r) => { const m = !q || (r.dataset.search || '').includes(q); r.classList.toggle('hidden', !m); if (m) shown += 1; });
    const empty = $('#winfw-nomatch'); if (empty) empty.classList.toggle('hidden', shown > 0);
  }

  function applyWinTaskFilter() {
    const inp = $('#win-task-search'); if (!inp) return;
    const q = inp.value.trim().toLowerCase(); let shown = 0;
    $$('[data-task-row]', view()).forEach((r) => { const m = !q || (r.dataset.search || '').includes(q); r.classList.toggle('hidden', !m); if (m) shown += 1; });
    const empty = $('#win-task-nomatch'); if (empty) empty.classList.toggle('hidden', shown > 0);
  }

  async function runDiskAnalyze(node, btn) {
    const inp = $('#disk-path-input');
    const path = inp ? inp.value.trim() : '';
    state.diskPath = state.diskPath || {}; state.diskPath[node] = path;
    setBtnBusy(btn, true);
    try {
      const disk = await api('/nodes/linux/disk?refresh=true' + (path ? `&path=${encodeURIComponent(path)}` : ''));
      const cache = (state.nodeExtra[node] || {}).maintenance;
      if (cache && cache.data) { cache.data.disk = disk; cache.ts = Date.now(); }
      drawNode(node);
    } catch (err) { toast(err.message, 'error', 5000); setBtnBusy(btn, false); }
  }

  function overviewTabHTML(node, n, procs, isL) {
    const procRows = procs.map((p) => `<tr>
      <td><span class="mono" style="font-size:11.8px;color:var(--text-2)">${p.pid}</span></td>
      <td><span class="cell-main" style="font-size:12.6px">${esc(p.name || '—')}</span></td>
      <td style="color:var(--text-3);font-size:12px">${esc(p.user || '—')}</td>
      <td class="mono" style="font-size:12px">${isL ? fmtNum(p.cpu, 1) + '%' : fmtNum(p.cpu, 1) + ' s'}</td>
      <td class="mono" style="font-size:12px">${fmtMB(p.mem_mb)}</td>
      <td><div class="proc-cmd" title="${esc(p.cmd || '')}">${esc(p.cmd || p.name || '')}</div></td>
      <td class="actions"><button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-node-action="kill" data-pid="${p.pid}" data-pname="${esc(p.name || '')}" ${p.protected ? 'disabled title="Protected process — cannot be killed from Stratos"' : 'title="Kill process"'} aria-label="Kill process">${icon('x')}</button></td>
    </tr>`).join('');
    const range = (state.nodeRange && state.nodeRange[node]) || 'live';
    const hist = state.nodeHistory && state.nodeHistory[node];
    const isLive = range === 'live';
    const rangeLabel = { live: 'Live', '1h': '1h', '6h': '6h', '24h': '24h' }[range] || 'Live';
    const series = isLive ? (n.history || []) : ((hist && hist.range === range && hist.points) ? hist.points.map((p) => ({ cpu: p.cpu, mem: p.mem })) : []);
    const rangeTabs = [['live', 'Live'], ['1h', '1h'], ['6h', '6h'], ['24h', '24h']].map(([k, l]) => `<button type="button" class="pill-tab ${range === k ? 'active' : ''}" data-node-range="${k}">${l}</button>`).join('');
    const histFoot = isLive
      ? `Last sample ${esc(timeAgo(new Date((Number(n.updated) || Date.now() / 1000) * 1000).toISOString()))}`
      : (hist && hist.range === range && hist.points ? `Persisted history · ${rangeLabel} · ${hist.points.length} points` : `Loading ${rangeLabel} history…`);
    return `${nodeMetricCards(n, node)}
      <div class="node-cols">
        <section class="card">
          <div class="card-head"><div><div class="card-title">Telemetry</div><div class="card-sub">CPU and memory percentage${isLive ? ', sampled live in the background' : ' · persisted history (samples stored every 30s, kept 7 days)'}</div></div><div class="pill-tabs range-tabs">${rangeTabs}</div></div>
          <div class="card-body" style="padding-bottom:12px">${chartLegend()}<div class="node-chart lg">${telemetryChart(series, `node-${node}-${range}`)}</div></div>
          <div class="card-foot"><span class="dim" style="font-size:12px">${histFoot}</span><span class="dim" style="font-size:12px">${isLive ? '0–100% scale · auto-refresh every 6s on this tab' : '0–100% scale · SQLite metric_samples'}</span></div>
        </section>
        ${nodeSystemInfo(n, node)}
      </div>
      <section class="card" style="margin-bottom:14px">
        <div class="card-head"><div><div class="card-title">Top processes</div><div class="card-sub">${isL ? 'Sorted by instantaneous CPU usage' : 'Sorted by cumulative CPU time — Windows exposes process CPU as total seconds'}</div></div><span class="badge gray">${procs.length} shown</span></div>
        <div class="table-wrap" style="margin-top:14px"><table class="data"><thead><tr><th>PID</th><th>Process</th><th>User</th><th>${isL ? 'CPU %' : 'CPU time'}</th><th>Memory</th><th>Command</th><th class="actions">Kill</th></tr></thead><tbody>${procRows || `<tr><td colspan="7"><div class="table-empty">No process data available.</div></td></tr>`}</tbody></table></div>
      </section>`;
  }

  function servicesTabHTML(node, cache, isL) {
    const units = cache.units || [];
    const filter = String((state.serviceFilter && state.serviceFilter[node]) || '');
    const sysState = node === 'linux' ? (cache.systemdState || (cache.detail && cache.detail.systemd_state) || 'unknown') : '';
    const svcRows = units.map((u) => serviceRowHTML(node, u)).join('');
    const svcTitle = isL ? 'Systemd services' : 'Windows services';
    const svcSub = isL ? `${units.length} units loaded on the Linux host · actions run as root via the privileged helper` : `${units.length} services registered on the Windows host · actions run with Administrator rights`;
    if (!units.length) return nodeLoadingCard(svcTitle.toLowerCase());
    return `<section class="card">
      <div class="card-head">
        <div><div class="card-title">${svcTitle} ${isL ? `<span class="badge ${sysState === 'running' ? 'green' : 'amber'}" style="margin-left:2px"><span class="dot ${sysState === 'running' ? 'green' : 'amber'}"></span>systemd ${esc(sysState)}</span>` : ''}</div><div class="card-sub">${svcSub}</div></div>
        <div class="search-box">${icon('search')}<input id="node-svc-search" placeholder="Filter ${units.length} services…" value="${esc(filter)}" autocomplete="off" spellcheck="false" /></div>
      </div>
      <div class="table-wrap svc-scroll" style="margin-top:14px"><table class="data"><thead><tr><th>State</th><th>${isL ? 'Unit' : 'Service'}</th><th>${isL ? 'Description' : 'Start type'}</th><th class="actions">Actions</th></tr></thead><tbody>${svcRows}</tbody></table></div>
      <div class="filter-empty hidden" id="node-svc-nomatch">No services match “<span></span>”.</div>
    </section>`;
  }

  async function setNodeRange(node, range) {
    if (!['live', '1h', '6h', '24h'].includes(range)) range = 'live';
    state.nodeRange = state.nodeRange || {};
    state.nodeRange[node] = range;
    if (range === 'live') { drawNode(node); return; }
    state.nodeHistory = state.nodeHistory || {};
    state.nodeHistory[node] = { range, points: null };
    drawNode(node);
    const minutes = { '1h': 60, '6h': 360, '24h': 1440 }[range] || 60;
    try {
      const res = await api(`/metrics/history?node=${node}&minutes=${minutes}`);
      if (((state.nodeRange && state.nodeRange[node]) || 'live') !== range) return;
      state.nodeHistory[node] = { range, points: res.points || [], count: res.count || 0 };
      if (state.route === 'node/' + node && (state.nodeTab[node] || 'overview') === 'overview') drawNode(node);
    } catch (err) {
      state.nodeHistory[node] = { range, points: [], error: err.message };
      if (state.route === 'node/' + node) drawNode(node);
      toast(err.message, 'error');
    }
  }

  function drawNode(node) {
    const v = view();
    const cache = (state.nodeCache || {})[node];
    if (!v || !cache) return;
    const n = cache.detail;
    const isL = node === 'linux';
    const procs = cache.processes || [];
    const online = !!n.online;
    const tab = NODE_TABS.some((t) => t[0] === state.nodeTab[node]) ? state.nodeTab[node] : 'overview';
    state.nodeTab[node] = tab;
    const labels = nodeTabLabels(node);

    const tabBar = `<div class="node-tabs" id="node-tabs">${NODE_TABS.map(([key, , ic]) => `<button type="button" class="node-tab ${tab === key ? 'active' : ''}" data-node-tab="${key}">${icon(ic)}<span>${esc(labels[key])}</span></button>`).join('')}</div>`;

    let content = '';
    if (tab === 'overview') {
      content = overviewTabHTML(node, n, procs, isL);
    } else if (tab === 'services') {
      content = servicesTabHTML(node, cache, isL);
    } else {
      const extra = (state.nodeExtra || {})[node] && state.nodeExtra[node][tab];
      if (!extra) {
        content = nodeLoadingCard(labels[tab]);
      } else if (extra.error) {
        content = nodeExtraErrorCard(node, tab, extra.error);
      } else {
        const data = extra.data || {};
        if (tab === 'network') content = networkTabHTML(node, data);
        else if (tab === 'automation') content = isL ? linuxAutomationHTML(data) : winTasksHTML(data);
        else if (tab === 'maintenance') content = isL ? linuxMaintenanceHTML(node, data) : winMaintenanceHTML(node, data);
      }
    }

    v.innerHTML = `
      <div class="page-head">
        <div>
          <div class="node-hero" style="margin-bottom:2px">
            ${osIco(node)}
            <div>
              <h1 class="page-title" style="font-size:24px">${esc(n.hostname || OS_META[node].label)}</h1>
              <div class="node-hero-os"><span>${esc(n.os || '—')}</span>${n.version ? `<span>· ${esc(n.version)}</span>` : ''}<span class="badge ${online ? 'green' : 'red'}"><span class="dot ${online ? 'green pulse' : 'red'}"></span>${online ? 'Online' : 'Offline'}</span></div>
            </div>
          </div>
          <p class="page-sub">${isL ? 'Full Linux control: telemetry, processes, systemd, ports, firewall, timers, cron, packages, users and disk usage — plus terminal and files. Root operations run through the privileged Docker helper.' : 'Full Windows admin: telemetry, services, processes, ports, firewall, Task Scheduler, Event Viewer, startup items, updates, terminal and files.'}</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-secondary" data-node-action="files">${icon('folder')}Browse files</button>
          <button type="button" class="btn btn-primary" data-node-action="terminal">${icon('terminal')}Open terminal</button>
        </div>
      </div>
      ${!online ? `<div class="notice danger">${icon('triangle-alert')}<div class="grow"><b>${OS_META[node].label} node is not reporting.</b> ${esc(n.error || 'Telemetry is stale or unavailable.')}</div></div>` : ''}
      ${tabBar}
      <div class="node-tab-body">${content}</div>`;

    if (tab === 'services') {
      const fs = $('#node-svc-nomatch');
      const filter = String((state.serviceFilter && state.serviceFilter[node]) || '');
      if (fs && filter) { fs.querySelector('span').textContent = filter; applyNodeServiceFilter(node); }
    } else if (tab === 'network') {
      applyWinFwFilter();
    } else if (tab === 'automation') {
      applyWinTaskFilter();
    }

    v.onclick = async (e) => {
      const tabBtn = e.target.closest('[data-node-tab]');
      if (tabBtn) { await activateNodeTab(node, tabBtn.dataset.nodeTab); return; }
      const rangeBtn = e.target.closest('[data-node-range]');
      if (rangeBtn) { await setNodeRange(node, rangeBtn.dataset.nodeRange); return; }
      const preset = e.target.closest('[data-disk-preset]');
      if (preset) {
        const inp = $('#disk-path-input'); if (inp) inp.value = preset.dataset.diskPreset;
        await runDiskAnalyze(node, $('#disk-analyze-btn'));
        return;
      }
      const b = e.target.closest('[data-node-action]');
      if (!b) return;
      const act = b.dataset.nodeAction;
      if (act === 'terminal') { state.terminalPref = { node, root: false }; S.go('terminal'); return; }
      if (act === 'files') {
        state.files.node = node; state.files.root = false;
        state.files.path = ((state.files.defaults || DEFAULT_PATHS)[node]) || DEFAULT_PATHS[node];
        S.go('files'); return;
      }
      if (act === 'retry-tab') { await reloadNodeExtra(node, b.dataset.tab || tab); return; }
      if (act === 'disk-analyze') { await runDiskAnalyze(node, b); return; }
      if (act === 'kill') {
        const pid = Number(b.dataset.pid), pname = b.dataset.pname || 'process';
        if (b.disabled) return;
        const ok = await confirmDialog({
          title: `Kill ${pname} (PID ${pid})?`,
          message: `Send a termination signal to PID <b>${pid}</b> on the ${OS_META[node].label} host. Unsaved work in this process is lost.`,
          detail: 'Kernel threads and Stratos-protected processes cannot be killed.',
          confirmLabel: 'Kill process', danger: true,
        });
        if (!ok) return;
        setBtnBusy(b, true);
        try {
          const res = await api(`/nodes/${node}/processes/${pid}/kill`, { method: 'POST' });
          toast(`${pname} (PID ${pid}): ${res.detail || 'terminated'}`, 'success');
          await viewNode(node, true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(b, false); }
        return;
      }
      if (act === 'systemd' || act === 'winsvc') {
        const svcAct = b.dataset.svcAct, key = b.dataset.key;
        const isSystemd = act === 'systemd';
        if (svcAct !== 'start') {
          const ok = await confirmDialog({
            title: `${svcAct === 'stop' ? 'Stop' : 'Restart'} ${isSystemd ? 'systemd unit' : 'Windows service'} "${key}"?`,
            message: svcAct === 'stop' ? 'Stopping a service interrupts whatever depends on it.' : 'Restarting a service briefly interrupts whatever depends on it.',
            detail: isSystemd ? `Runs <code style="font-family:var(--mono);font-size:11.5px">systemctl ${svcAct} ${esc(key)}</code> on the Linux host as root through the privileged helper.` : `Runs <code style="font-family:var(--mono);font-size:11.5px">${svcAct === 'stop' ? 'Stop-Service' : 'Restart-Service'} ${esc(key)}</code> on the Windows host as Administrator.`,
            confirmLabel: svcAct === 'stop' ? 'Stop service' : 'Restart service', danger: svcAct === 'stop',
          });
          if (!ok) return;
        }
        setBtnBusy(b, true);
        try {
          if (isSystemd) await api('/nodes/linux/systemd/action', { method: 'POST', body: { unit: key, action: svcAct } });
          else await api('/nodes/windows/services/action', { method: 'POST', body: { name: key, action: svcAct } });
          toast(`${key}: ${svcAct === 'stop' ? 'stopped' : svcAct === 'restart' ? 'restarted' : 'started'}`, 'success');
          if (state.nodeCache && state.nodeCache[node]) state.nodeCache[node].svcAt = 0;
          await loadNodeServices(node, true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(b, false); }
        return;
      }
      if (act === 'wintask') {
        const taskAct = b.dataset.taskAct, tpath = b.dataset.path, tname = b.dataset.name;
        if (taskAct === 'run' || taskAct === 'disable') {
          const ok = await confirmDialog({
            title: taskAct === 'run' ? `Run scheduled task "${tname}" now?` : `Disable scheduled task "${tname}"?`,
            message: taskAct === 'run' ? `Starts task <code style="font-family:var(--mono);font-size:11.5px">${esc(tpath)}${esc(tname)}</code> immediately on the Windows host.` : `Task <code style="font-family:var(--mono);font-size:11.5px">${esc(tpath)}${esc(tname)}</code> will no longer run on its triggers until re-enabled.`,
            confirmLabel: taskAct === 'run' ? 'Run task' : 'Disable task', danger: taskAct === 'disable',
          });
          if (!ok) return;
        }
        setBtnBusy(b, true);
        try {
          await api('/nodes/windows/tasks/action', { method: 'POST', body: { path: tpath, name: tname, action: taskAct } });
          toast(`Task "${tname}": ${taskAct === 'run' ? 'started' : taskAct === 'enable' ? 'enabled' : 'disabled'}`, 'success');
          await reloadNodeExtra(node, 'automation');
        } catch (err) { toast(err.message, 'error', 6000); setBtnBusy(b, false); }
        return;
      }
      if (act === 'winfw') {
        const fwAct = b.dataset.fwAct, rname = b.dataset.name;
        if (fwAct === 'disable') {
          const ok = await confirmDialog({
            title: `Disable firewall rule "${rname}"?`,
            message: 'Inbound traffic previously allowed by this Windows Firewall rule will be blocked (subject to other rules).',
            confirmLabel: 'Disable rule', danger: true,
          });
          if (!ok) return;
        }
        setBtnBusy(b, true);
        try {
          await api('/nodes/windows/firewall/action', { method: 'POST', body: { name: rname, action: fwAct } });
          toast(`Firewall rule "${rname}" ${fwAct}d`, 'success');
          await reloadNodeExtra(node, 'network');
        } catch (err) { toast(err.message, 'error', 6000); setBtnBusy(b, false); }
      }
    };
    v.oninput = (e) => {
      const id = e.target && e.target.id;
      if (id === 'node-svc-search') {
        state.serviceFilter[node] = e.target.value;
        const sp = $('#node-svc-nomatch span'); if (sp) sp.textContent = e.target.value;
        applyNodeServiceFilter(node);
      } else if (id === 'winfw-search') applyWinFwFilter();
      else if (id === 'win-task-search') applyWinTaskFilter();
    };
    v.onchange = async (e) => {
      if (e.target && (e.target.id === 'win-events-log' || e.target.id === 'win-events-level')) {
        const log = ($('#win-events-log') || {}).value || 'System';
        const level = ($('#win-events-level') || {}).value || 'error';
        state.winEventFilter = { log, level };
        try {
          const events = await api(`/nodes/windows/events?log=${encodeURIComponent(log)}&level=${encodeURIComponent(level)}&limit=40&refresh=true`);
          const cache = (state.nodeExtra.windows || {}).maintenance;
          if (cache && cache.data) { cache.data.events = events; cache.ts = Date.now(); }
          if (state.route === 'node/windows') drawNode('windows');
        } catch (err) { toast(err.message, 'error'); }
      }
    };
    v.onkeydown = async (e) => {
      if (e.key === 'Enter' && e.target && e.target.id === 'disk-path-input') {
        e.preventDefault();
        await runDiskAnalyze(node, $('#disk-analyze-btn') || document.activeElement);
      }
    };
    v.onsubmit = null;
  }

  async function viewNode(node, soft = false) {
    const route = 'node/' + node;
    if (state.route !== route) return;
    if (!soft) setLoading();
    try {
      const [detail, procsRes] = await Promise.all([api(`/nodes/${node}`), api(`/nodes/${node}/processes?limit=12`)]);
      if (state.route !== route) return;
      detail.id = node;
      state.nodes[node] = detail;
      state.nodeCache = state.nodeCache || {};
      const prev = state.nodeCache[node] || {};
      state.nodeCache[node] = {
        ...prev, detail, processes: (procsRes && procsRes.processes) || [],
        units: prev.units || [], svcAt: prev.svcAt || 0, systemdState: detail.systemd_state || prev.systemdState || '',
      };
      syncNav();
      drawNode(node);
      const tab = state.nodeTab[node] || 'overview';
      if (tab === 'services') loadNodeServices(node, false);
      else if (tab !== 'overview') ensureNodeTab(node, tab);
    } catch (err) {
      if (soft) return;
      throw err;
    }
  }

  // ---------------------------------------------------------------------------
  // Terminal
  // ---------------------------------------------------------------------------

  const XTERM_THEME = {
    background: '#070b12', foreground: '#dbe6f5', cursor: '#5eead4', cursorAccent: '#070b12',
    selectionBackground: 'rgba(94,234,212,0.26)', black: '#0b1220', red: '#fb7185', green: '#34d399',
    yellow: '#fbbf24', blue: '#60a5fa', magenta: '#a78bfa', cyan: '#5eead4', white: '#dbe6f5',
    brightBlack: '#5b6b82', brightRed: '#fda4af', brightGreen: '#6ee7b7', brightYellow: '#fde68a',
    brightBlue: '#93c5fd', brightMagenta: '#c4b5fd', brightCyan: '#99f6e4', brightWhite: '#ffffff',
  };

  function setTermStatus(text, cls = '') {
    const el = $('#term-status');
    if (!el) return;
    const dotCls = cls === 'off' ? 'amber' : cls === 'err' ? 'red' : cls === 'on' ? 'green pulse' : '';
    el.className = 'term-status ' + cls;
    el.innerHTML = `<span class="dot ${dotCls}"></span>${esc(text)}`;
    const dot = $('#term-dot');
    if (dot) dot.style.background = cls === 'on' ? '#34d399' : cls === 'off' ? '#fbbf24' : cls === 'err' ? '#fb7185' : '#677890';
  }

  async function viewTerminal() {
    if (state.route !== 'terminal') return;
    state.terminalPref = state.terminalPref || { node: 'linux', root: false };
    if (state.terminalPref.root && state.terminalPref.node !== 'linux') state.terminalPref.root = false;
    if (state.terminalPref.instanceId) { state.terminalPref.root = false; state.terminalPref.node = 'linux'; }
    if (!window.Terminal || !window.FitAddon) {
      view().innerHTML = `<div class="error-state"><div class="e-ico">${icon('triangle-alert')}</div><h3>Terminal assets did not load</h3><p>The xterm.js bundle at /assets/vendor is missing.</p></div>`;
      return;
    }
    const v = view();
    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Terminal</h1><p class="page-sub">A real bash PTY on Linux and a PowerShell session on Windows. Toggle the root shell when you need unrestricted access to the Linux host.</p></div>
      </div>
      <div class="notice warn hidden" id="term-root-note">${icon('shield-check')}<div class="grow"><b>Root shell enabled.</b> You are root on the Linux host through the privileged helper — every command can modify the whole machine. Turn the toggle off to return to your normal user.</div></div>
      <div class="card term-shell">
        <div class="term-top">
          <div class="term-title"><span class="t-dot" id="term-dot"></span><span class="t-caption" id="term-caption">Starting session…</span></div>
          <div class="term-tools">
            <div class="seg" id="term-os">
              <button type="button" class="seg-btn" data-os="linux">${icon('terminal')}Linux</button>
              <button type="button" class="seg-btn win" data-os="windows">${icon('app-window')}Windows</button>
            </div>
            <label class="switch" id="term-root-wrap" title="Unrestricted root shell on the Linux host"><input type="checkbox" id="term-root" /><span class="track"></span><span class="sw-label">${icon('shield-check')}Root shell</span></label>
            <button type="button" class="btn btn-ghost btn-sm" id="term-reconnect">${icon('refresh-cw')}Reconnect</button>
          </div>
        </div>
        <div class="term-body"><div id="terminal"></div></div>
        <div class="term-foot">
          <span class="term-status" id="term-status"><span class="dot"></span>Connecting…</span>
          <span class="term-hint" id="term-hint"></span>
        </div>
      </div>`;

    let session = null;

    function teardown() {
      if (!session) return;
      const s = session; session = null;
      s.closing = true;
      try { if (s.ro) s.ro.disconnect(); } catch (e) {}
      try { if (s.ws) { s.ws.onclose = null; s.ws.onmessage = null; s.ws.onerror = null; s.ws.close(); } } catch (e) {}
      try { if (s.term) s.term.dispose(); } catch (e) {}
      const holder = $('#terminal');
      if (holder) holder.innerHTML = '';
    }

    function syncTerminalChrome() {
      const pref = state.terminalPref;
      const isLinux = pref.node === 'linux';
      $$('#term-os .seg-btn').forEach((b) => b.classList.toggle('active', b.dataset.os === pref.node));
      const inContainer = !!(isLinux && pref.instanceId);
      const rootCb = $('#term-root');
      const rootWrap = $('#term-root-wrap');
      rootCb.checked = isLinux && !inContainer && !!pref.root;
      rootCb.disabled = !isLinux || inContainer;
      rootWrap.classList.toggle('disabled', !isLinux || inContainer);
      rootWrap.title = inContainer ? 'Root shell applies to host terminals only' : (!isLinux ? 'Root shell applies to the Linux node only' : (pref.root ? 'Disable root shell' : 'Enable an unrestricted root shell on the Linux host'));
      $('#term-root-note').classList.toggle('hidden', !(isLinux && !inContainer && pref.root));
      const linuxHost = (state.nodes && state.nodes.linux && state.nodes.linux.hostname) || 'Linux host';
      $('#term-hint').innerHTML = isLinux
        ? (inContainer ? `Shell inside container <b>${esc(pref.instanceName || pref.instanceId)}</b> · type <code>exit</code> to close` : (pref.root ? `Root shell · bash on <code>${esc(linuxHost)}</code> via privileged helper` : 'Real PTY · bash on Linux'))
        : 'Line-mode PowerShell · commands run on the Windows host';
    }

    function mountTerminal() {
      teardown();
      syncTerminalChrome();
      const pref = state.terminalPref;
      const isLinux = pref.node === 'linux';
      const holder = $('#terminal');
      holder.innerHTML = '';
      const caption = $('#term-caption');
      caption.textContent = isLinux
        ? (pref.instanceId ? `container — ${pref.instanceName || pref.instanceId}` : (pref.root ? 'root shell — Linux host' : 'bash — Linux host'))
        : 'PowerShell — Windows host';
      setTermStatus('Connecting…', '');

      const term = new window.Terminal({
        fontFamily: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 13, lineHeight: 1.35,
        cursorBlink: true, cursorStyle: 'bar', scrollback: 5000, theme: XTERM_THEME, allowProposedApi: true,
        convertEol: false, rightClickSelectsWord: true,
      });
      const fit = new window.FitAddon.FitAddon();
      term.loadAddon(fit);
      term.open(holder);
      session = { term, fit, ws: null, ro: null, closing: false };
      const s = session;

      const sendResize = () => {
        if (!s.ws || s.ws.readyState !== 1) return;
        try { s.ws.send(JSON.stringify({ type: 'resize', cols: s.term.cols, rows: s.term.rows })); } catch (e) {}
      };
      const doFit = () => {
        try { s.fit.fit(); } catch (e) {}
      };
      requestAnimationFrame(() => { doFit(); sendResize(); });
      if (window.ResizeObserver) {
        s.ro = new ResizeObserver(() => { doFit(); });
        s.ro.observe($('.term-body'));
      }

      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const instanceParam = isLinux && pref.instanceId ? `&instance=${encodeURIComponent(pref.instanceId)}` : '';
      const url = `${proto}//${location.host}/ws/terminal?node=${pref.node}&root=${isLinux && pref.root ? 1 : 0}${instanceParam}&cols=${term.cols || 120}&rows=${term.rows || 32}`;
      let ws;
      try { ws = new WebSocket(url); } catch (err) { setTermStatus('WebSocket failed to open', 'err'); return; }
      s.ws = ws;

      ws.onopen = () => {
        if (s.closing) return;
        doFit();
        sendResize();
        setTermStatus('Connected', 'on');
        setTimeout(() => { doFit(); sendResize(); term.focus(); }, 60);
      };
      ws.onmessage = (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch (e) { return; }
        if (msg.type === 'output') { s.term.write(msg.data || ''); }
        else if (msg.type === 'exit') {
          s.term.write(`\r\n\x1b[2m[process exited${msg.code ? ' with code ' + msg.code : ''}]\x1b[0m\r\n`);
          setTermStatus('Session ended — press Reconnect', 'off');
        } else if (msg.type === 'error') {
          s.term.write(`\r\n\x1b[31m${msg.message || 'Terminal error'}\x1b[0m\r\n`);
          setTermStatus(msg.message || 'Terminal error', 'err');
          if (msg.code === 401) { setTimeout(() => S.showLogin('Your session has expired. Sign in again.'), 300); }
        }
      };
      ws.onerror = () => {
        if (!s.closing) setTermStatus('Connection error — press Reconnect', 'err');
      };
      ws.onclose = (ev) => {
        if (s.closing) return;
        if (ev.code === 4401) { S.showLogin('Your session has expired. Sign in again.'); return; }
        setTermStatus('Disconnected — press Reconnect', ev.code === 1000 ? 'off' : 'err');
      };
      term.onData((data) => {
        if (s.ws && s.ws.readyState === 1) {
          try { s.ws.send(JSON.stringify({ type: 'input', data })); } catch (e) {}
        }
      });
      term.onResize(() => sendResize());
    }

    syncTerminalChrome();

    $('#term-os').addEventListener('click', (e) => {
      const b = e.target.closest('[data-os]');
      if (!b) return;
      if (b.dataset.os === state.terminalPref.node && !state.terminalPref.instanceId) return;
      state.terminalPref.node = b.dataset.os;
      state.terminalPref.instanceId = null;
      state.terminalPref.instanceName = null;
      if (b.dataset.os !== 'linux') state.terminalPref.root = false;
      mountTerminal();
    });
    $('#term-root').addEventListener('change', async (e) => {
      const cb = e.target;
      if (state.terminalPref.node !== 'linux') { cb.checked = false; return; }
      if (cb.checked) {
        const ok = await confirmDialog({
          title: 'Enable root shell?',
          message: 'Stratos will open an <b>unrestricted root shell</b> on the Linux host through a privileged Docker helper container. Anything you run can modify or break the whole machine.',
          detail: 'Leave the toggle off if you only need your normal user account. Root mode is reset when you leave the Terminal page.',
          confirmLabel: 'Enable root shell', danger: true,
        });
        if (!ok) { cb.checked = false; return; }
        state.terminalPref.root = true;
      } else {
        state.terminalPref.root = false;
      }
      mountTerminal();
    });
    $('#term-reconnect').addEventListener('click', () => mountTerminal());

    S.reconnectTerminal = () => { mountTerminal(); };
    S.activeTerminalCleanup = () => {
      teardown();
      state.terminalPref.root = false;
      state.terminalPref.instanceId = null;
      state.terminalPref.instanceName = null;
      S.reconnectTerminal = null;
    };

    mountTerminal();
    v.onclick = null; v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  // ---------------------------------------------------------------------------
  // Files
  // ---------------------------------------------------------------------------

  function joinPath(node, dir, name) {
    if (node === 'windows') {
      const d = String(dir || 'C:\\').replace(/\\+$/, '');
      return `${d}\\${name}`;
    }
    const d = String(dir || '/').replace(/\/+$/, '');
    return `${d}/${name}`;
  }

  function buildCrumbs(node, path) {
    const out = [];
    if (node === 'windows') {
      const parts = String(path || 'C:\\').split('\\').filter((x) => x.length);
      if (!parts.length) return [{ label: 'C:', path: 'C:\\' }];
      let cur = '';
      parts.forEach((part, i) => {
        if (i === 0) { cur = part + '\\'; out.push({ label: part, path: cur }); }
        else { cur = cur.replace(/\\+$/, '') + '\\' + part; out.push({ label: part, path: cur }); }
      });
    } else {
      out.push({ label: '/', path: '/' });
      let cur = '';
      String(path || '/').split('/').filter((x) => x.length).forEach((part) => {
        cur = cur + '/' + part;
        out.push({ label: part, path: cur });
      });
    }
    return out;
  }

  function fmtFileSize(n) {
    const v = Number(n) || 0;
    if (v < 1024) return `${v} B`;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(v < 10240 ? 1 : 0)} KB`;
    if (v < 1024 * 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(1)} MB`;
    return `${(v / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function fileVisual(entry) {
    if (entry.is_dir) return { icon: 'folder', cls: 'dir' };
    const nm = String(entry.name || '').toLowerCase();
    const codeExt = ['.js', '.mjs', '.ts', '.tsx', '.jsx', '.json', '.py', '.sh', '.bash', '.yml', '.yaml', '.toml', '.ini', '.conf', '.cfg', '.service', '.ps1', '.html', '.css', '.xml', '.sql', '.go', '.rs', '.rb', '.php', '.c', '.h', '.cpp', '.java'];
    if (codeExt.some((x) => nm.endsWith(x))) return { icon: 'file-code', cls: 'code' };
    if (nm.endsWith('.md') || nm.endsWith('.txt') || nm.endsWith('.log') || nm.startsWith('dockerfile') || nm.startsWith('readme')) return { icon: 'file-text', cls: '' };
    return { icon: 'file', cls: '' };
  }

  function fileDownloadHref(f) {
    return `/api/files/download?node=${encodeURIComponent(f.node)}&path=${encodeURIComponent(f.path)}&root=${f.root ? 1 : 0}`;
  }

  async function viewFiles(soft = false) {
    if (state.route !== 'files') return;
    if (!soft) setLoading();
    if (!state.files.defaults) {
      try { state.files.defaults = await api('/files/defaults'); } catch (err) { state.files.defaults = { ...DEFAULT_PATHS }; }
    }
    const f = state.files;
    if (!f.path) f.path = (f.defaults && f.defaults[f.node]) || DEFAULT_PATHS[f.node];
    const q = `node=${encodeURIComponent(f.node)}&path=${encodeURIComponent(f.path)}&root=${f.root ? 1 : 0}`;
    let data;
    try {
      data = await api('/files/list?' + q);
    } catch (err) {
      if (err.status === 404 && f.path !== ((f.defaults && f.defaults[f.node]) || DEFAULT_PATHS[f.node])) {
        f.path = (f.defaults && f.defaults[f.node]) || DEFAULT_PATHS[f.node];
        f.root = false;
        toast('That folder no longer exists — returned to your home folder', 'info');
        data = await api(`/files/list?node=${encodeURIComponent(f.node)}&path=${encodeURIComponent(f.path)}&root=0`);
      } else { if (soft) { toast(err.message, 'error'); return; } throw err; }
    }
    if (state.route !== 'files') return;
    f.entries = data.entries || [];
    f.parent = data.parent;
    f.path = data.path;
    f.root_mode = data.root_mode;
    drawFiles();
  }

  function drawFiles() {
    const v = view();
    const f = state.files;
    const node = f.node;
    const isL = node === 'linux';
    const entries = f.entries || [];
    const crumbs = buildCrumbs(node, f.path);
    const canUp = !!f.parent;
    const rootOn = isL && !!f.root;

    const crumbHtml = crumbs.map((c, i) => `${i ? `<span class="crumb-sep">${icon('chevron-right')}</span>` : ''}<button type="button" class="crumb ${i === crumbs.length - 1 ? 'current' : ''}" data-file-crumb="${esc(c.path)}">${esc(c.label)}</button>`).join('');

    const rows = entries.map((e) => {
      const vis = fileVisual(e);
      return `<tr>
        <td><button type="button" class="file-name ${e.is_dir ? 'dir' : ''}" data-file-open="${esc(e.path)}" data-isdir="${e.is_dir ? 1 : 0}" title="${e.is_dir ? 'Open folder' : 'Open / edit file'}"><span class="file-ico ${vis.cls} ${e.hidden ? 'hidden-file' : ''}">${icon(vis.icon)}</span><span class="truncate" style="max-width:560px;${e.hidden ? 'opacity:.78' : ''}">${esc(e.name)}</span>${e.kind === 'symlink' ? '<span class="badge gray">link</span>' : ''}</button></td>
        <td class="mono" style="color:var(--text-2);font-size:12px">${e.is_dir ? '—' : fmtFileSize(e.size)}</td>
        <td style="color:var(--text-3);white-space:nowrap">${esc(fmtDate(e.modified))}</td>
        <td class="actions"><div class="cell-actions">
          ${e.is_dir ? `<button type="button" class="btn btn-ghost btn-icon btn-sm" data-file-open="${esc(e.path)}" data-isdir="1" title="Open folder" aria-label="Open folder">${icon('folder-open')}</button>` : `<a class="btn btn-ghost btn-icon btn-sm" href="${fileDownloadHref({ node, path: e.path, root: rootOn })}" title="Download file" aria-label="Download file">${icon('download')}</a>`}
          <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-file-delete="${esc(e.path)}" data-isdir="${e.is_dir ? 1 : 0}" data-name="${esc(e.name)}" title="Delete" aria-label="Delete">${icon('trash-2')}</button>
        </div></td>
      </tr>`;
    }).join('');

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Files</h1><p class="page-sub">Browse, edit, upload, download and delete files on either host. Root mode on Linux lets you touch system files as uid 0.</p></div>
        <div class="page-actions">
          <div class="seg" id="files-os">
            <button type="button" class="seg-btn ${isL ? 'active' : ''}" data-file-os="linux">${icon('terminal')}Linux</button>
            <button type="button" class="seg-btn win ${!isL ? 'active' : ''}" data-file-os="windows">${icon('app-window')}Windows</button>
          </div>
          ${isL ? `<label class="switch" id="files-root-wrap" title="${rootOn ? 'Disable root mode' : 'Read and write files as root on the Linux host'}">
            <input type="checkbox" id="files-root" ${rootOn ? 'checked' : ''} /><span class="track"></span><span class="sw-label">${icon('shield-check')}Root mode</span>
          </label>` : ''}
        </div>
      </div>
      ${rootOn ? `<div class="notice warn">${icon('shield-check')}<div class="grow"><b>Root mode is on.</b> You are browsing the Linux filesystem as root through the privileged helper. Writes and deletions affect the real host.</div></div>` : ''}
      <section class="card">
        <div class="toolbar">
          <div class="toolbar-left" style="flex:1;min-width:260px">
            <div class="path-bar">
              <button type="button" class="up-btn" data-file-up ${canUp ? '' : 'disabled'} title="Up one folder" aria-label="Up one folder">${icon('arrow-up')}</button>
              <div class="path-crumbs">${crumbHtml}</div>
            </div>
          </div>
          <div class="toolbar-right">
            <button type="button" class="btn btn-secondary btn-sm" data-action="files-refresh" title="Reload folder">${icon('refresh-cw')}Refresh</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="files-new-folder">${icon('folder-plus')}New folder</button>
            <button type="button" class="btn btn-primary btn-sm" data-action="files-upload">${icon('upload')}Upload</button>
            <input type="file" id="file-upload" multiple hidden />
          </div>
        </div>
        ${entries.length ? `<div class="table-wrap"><table class="data"><thead><tr><th>Name</th><th>Size</th><th>Modified</th><th class="actions">Actions</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('folder-open')}</div><h3>This folder is empty</h3><p>Upload a file or create a folder to get started.</p><button type="button" class="btn btn-primary btn-sm" data-action="files-upload">${icon('upload')}Upload file</button></div>`}
        <div class="card-foot"><span class="dim" style="font-size:12px">${entries.length} item${entries.length === 1 ? '' : 's'} · ${rootOn ? 'root mode' : (isL ? 'user mode' : 'Administrator')} · uploads up to 5 MB</span><span class="dim" style="font-size:12px">${isL ? 'Linux paths are absolute' : 'Windows drive paths — click a file to edit text'}</span></div>
      </section>`;

    v.onclick = async (e) => {
      const t = e.target;
      const osBtn = t.closest('[data-file-os]');
      if (osBtn) {
        const nn = osBtn.dataset.fileOs;
        if (nn === state.files.node) return;
        state.files.node = nn;
        state.files.root = false;
        state.files.path = ((state.files.defaults || DEFAULT_PATHS)[nn]) || DEFAULT_PATHS[nn];
        await viewFiles(false);
        return;
      }
      if (t.closest('[data-file-up]')) {
        if (state.files.parent) { state.files.path = state.files.parent; await viewFiles(true); }
        return;
      }
      const crumb = t.closest('[data-file-crumb]');
      if (crumb) { state.files.path = crumb.dataset.fileCrumb; await viewFiles(true); return; }
      const open = t.closest('[data-file-open]');
      if (open) {
        const p = open.dataset.fileOpen;
        if (open.dataset.isdir === '1') { state.files.path = p; await viewFiles(true); }
        else await openFileEditor(p);
        return;
      }
      const del = t.closest('[data-file-delete]');
      if (del) {
        const p = del.dataset.fileDelete, isDir = del.dataset.isdir === '1', nm = del.dataset.name || p;
        const ok = await confirmDialog({
          title: `Delete ${isDir ? 'folder' : 'file'} "${nm}"?`,
          message: isDir ? 'The folder and <b>everything inside it</b> will be permanently deleted.' : 'The file will be permanently deleted.',
          detail: `<code style="font-family:var(--mono);font-size:11.3px">${esc(p)}</code> on ${OS_META[state.files.node].label}${state.files.root ? ' as root' : ''}. This cannot be undone.`,
          confirmLabel: isDir ? 'Delete folder' : 'Delete file', danger: true,
        });
        if (!ok) return;
        try {
          await api('/files/delete', { method: 'POST', body: { node: state.files.node, path: p, root: !!state.files.root, recursive: true } });
          toast(`${isDir ? 'Folder' : 'File'} "${nm}" deleted`, 'success');
          await viewFiles(true);
        } catch (err) { toast(err.message, 'error'); }
        return;
      }
      const act = t.closest('[data-action]');
      if (act) {
        if (act.dataset.action === 'files-refresh') await viewFiles(true);
        else if (act.dataset.action === 'files-new-folder') openNewFolderModal();
        else if (act.dataset.action === 'files-upload') { const inp = $('#file-upload'); if (inp) inp.click(); }
      }
    };
    v.onchange = async (e) => {
      if (e.target && e.target.id === 'files-root') {
        const cb = e.target;
        if (cb.checked) {
          if (state.files.node !== 'linux') { cb.checked = false; return; }
          const ok = await confirmDialog({
            title: 'Enable root mode?',
            message: 'Stratos will list, read, edit, upload and delete files as <b>root</b> on the Linux host through the privileged helper. System files become writable.',
            detail: 'Root mode stays on only for this Files view and resets when you switch nodes or leave the page.',
            confirmLabel: 'Enable root mode', danger: true,
          });
          if (!ok) { cb.checked = false; return; }
          state.files.root = true;
        } else {
          state.files.root = false;
        }
        await viewFiles(true);
      } else if (e.target && e.target.id === 'file-upload') {
        const files = Array.from(e.target.files || []);
        e.target.value = '';
        await handleFileUploads(files);
      }
    };
    v.oninput = null; v.onsubmit = null;
  }

  function readFileBase64(file) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => { const s = String(fr.result || ''); resolve(s.slice(s.indexOf(',') + 1)); };
      fr.onerror = () => reject(new Error(`Could not read ${file.name}`));
      fr.readAsDataURL(file);
    });
  }

  async function handleFileUploads(files) {
    if (!files.length) return;
    const f = state.files;
    let uploaded = 0;
    for (const file of files) {
      if (file.size > 5 * 1024 * 1024) { toast(`${file.name} is larger than the 5 MB upload limit`, 'error'); continue; }
      const exists = (f.entries || []).find((en) => f.node === 'windows' ? en.name.toLowerCase() === file.name.toLowerCase() : en.name === file.name);
      if (exists) {
        const ok = await confirmDialog({ title: `Overwrite "${file.name}"?`, message: 'A file with this name already exists in this folder. Uploading replaces its contents.', confirmLabel: 'Overwrite file', danger: true });
        if (!ok) continue;
      }
      try {
        const b64 = await readFileBase64(file);
        await api('/files/write', { method: 'POST', body: { node: f.node, path: joinPath(f.node, f.path, file.name), content_b64: b64, root: !!f.root } });
        uploaded += 1;
      } catch (err) { toast(`${file.name}: ${err.message}`, 'error'); }
    }
    if (uploaded) toast(`Uploaded ${uploaded} file${uploaded === 1 ? '' : 's'}`, 'success');
    await viewFiles(true);
  }

  function openNewFolderModal() {
    const f = state.files;
    let name = 'new-folder';
    openModal({
      title: 'New folder',
      subtitle: `Create a folder inside <code style="font-family:var(--mono);font-size:11.5px">${esc(f.path)}</code>${f.root ? ' as root' : ''}.`,
      body: `<form id="nf-form" autocomplete="off" novalidate>
        <div class="form-error" id="nf-error">${icon('triangle-alert')}<span></span></div>
        <div class="field"><label for="nf-name">Folder name</label><input class="input input-mono" id="nf-name" value="${esc(name)}" maxlength="120" spellcheck="false" /></div>
        <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="nf-submit">${icon('folder-plus')}Create folder</button></div>
      </form>`,
      onMount(el) {
        const form = el.querySelector('#nf-form');
        const input = el.querySelector('#nf-name');
        const errBox = el.querySelector('#nf-error');
        const submit = el.querySelector('#nf-submit');
        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          errBox.classList.remove('show');
          const nm = input.value.trim();
          if (!nm || nm === '.' || nm === '..' || /[\\/]/.test(nm)) { showFormError(errBox, 'Enter a folder name without slashes.'); return; }
          setBtnBusy(submit, true);
          try {
            await api('/files/mkdir', { method: 'POST', body: { node: f.node, path: joinPath(f.node, f.path, nm), root: !!f.root } });
            closeModal(); toast(`Folder "${nm}" created`, 'success');
            await viewFiles(true);
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
        setTimeout(() => { input.focus(); input.select(); }, 40);
      },
    });
  }

  async function openFileEditor(path) {
    const f = state.files;
    let res;
    try {
      res = await api(`/files/read?node=${encodeURIComponent(f.node)}&path=${encodeURIComponent(path)}&root=${f.root ? 1 : 0}`);
    } catch (err) {
      if (err.status === 415) {
        toast('Binary file — downloading instead of editing', 'info');
        const a = document.createElement('a');
        a.href = `/api/files/download?node=${encodeURIComponent(f.node)}&path=${encodeURIComponent(path)}&root=${f.root ? 1 : 0}`;
        a.download = path.split(/[\\/]/).pop() || 'download';
        document.body.appendChild(a); a.click(); a.remove();
        return;
      }
      toast(err.message, 'error');
      return;
    }
    const base = path.split(/[\\/]/).pop() || 'file';
    const modeLabel = f.node === 'windows' ? 'Windows · Administrator' : (f.root ? 'Linux · root mode' : 'Linux · user mode');
    openModal({
      title: `${icon('file-text')} ${esc(base)}`,
      subtitle: `${modeLabel} · ${esc(path)} · ${fmtFileSize(res.size)}${res.truncated ? ' · preview truncated to 512 KB' : ''}`,
      size: 'wide',
      body: `<textarea class="editor-area" id="file-editor" spellcheck="false" wrap="off"></textarea>`,
      footer: `<a class="btn btn-secondary" href="${fileDownloadHref({ node: f.node, path, root: f.root })}" style="margin-right:auto">${icon('download')}Download</a><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="button" class="btn btn-primary" id="file-save-btn">${icon('save')}Save file</button>`,
      onMount(el) {
        const ta = el.querySelector('#file-editor');
        const btn = el.querySelector('#file-save-btn');
        ta.value = res.content || '';
        btn.addEventListener('click', async () => {
          setBtnBusy(btn, true);
          try {
            await api('/files/write', { method: 'POST', body: { node: f.node, path, content: ta.value, root: !!f.root } });
            closeModal(); toast(`Saved ${base}`, 'success');
            await viewFiles(true);
          } catch (err) { toast(err.message, 'error'); setBtnBusy(btn, false); }
        });
        ta.addEventListener('keydown', (e) => {
          if ((e.metaKey || e.ctrlKey) && e.key && e.key.toLowerCase() === 's') { e.preventDefault(); btn.click(); }
        });
        setTimeout(() => ta.focus(), 40);
      },
    });
  }

  // ---------------------------------------------------------------------------
  // Activity
  // ---------------------------------------------------------------------------

  function activityRowsHTML() {
    const evs = state.events || [];
    const q = String(state.activityQuery || '').trim().toLowerCase();
    const st = state.activityStatus || 'all';
    const subs = state.subsystems || [];
    const nameOf = (id) => { const s = subs.find((x) => x.id === id); return s ? s.name : ''; };
    const filtered = evs.filter((ev) => {
      if (st !== 'all' && ev.status !== st) return false;
      if (!q) return true;
      const info = eventInfo(ev);
      const hay = `${info.label} ${ev.action} ${ev.target || ''} ${ev.detail || ''} ${ev.actor || ''} ${nameOf(ev.subsystem_id) || ''} ${ev.subsystem_id || ''}`.toLowerCase();
      return hay.includes(q);
    });
    if (!filtered.length) return { html: `<tr><td colspan="7"><div class="table-empty">No events match your filters.</div></td></tr>`, count: 0, total: evs.length };
    const html = filtered.map((ev) => {
      const info = eventInfo(ev);
      const tone = ev.status === 'ok' ? 'ok' : 'error';
      const subName = ev.subsystem_id ? (nameOf(ev.subsystem_id) || ev.subsystem_id) : '';
      return `<tr>
        <td><div class="event-time" title="${esc(fmtFullDate(ev.ts))}"><span class="rel">${esc(timeAgo(ev.ts))}</span><span class="abs">${esc(fmtDate(ev.ts))}</span></div></td>
        <td><span class="event-title"><span class="event-ico ${tone}">${icon(info.icon)}</span>${esc(info.label)}</span></td>
        <td>${ev.subsystem_id ? `<span class="cell-main" style="font-size:12.3px">${esc(subName)}</span><div class="cell-sub mono">${esc(ev.subsystem_id)}</div>` : '<span class="dim">System</span>'}</td>
        <td><span class="mono" style="font-size:11.5px;color:var(--text-2);overflow-wrap:anywhere">${esc(ev.target || '—')}</span></td>
        <td style="color:var(--text-2);font-size:12.3px">${esc(ev.actor || 'admin')}</td>
        <td><span class="badge ${ev.status === 'ok' ? 'green' : 'red'}"><span class="dot ${ev.status === 'ok' ? 'green' : 'red'}"></span>${ev.status === 'ok' ? 'Success' : 'Failed'}</span></td>
        <td><div class="event-detail-cell">${esc(ev.detail || '—')}</div></td>
      </tr>`;
    }).join('');
    return { html, count: filtered.length, total: evs.length };
  }

  function refreshActivityTable() {
    const tb = $('#activity-tbody');
    if (!tb) return;
    const res = activityRowsHTML();
    tb.innerHTML = res.html;
    const count = $('#activity-count');
    if (count) count.textContent = `${res.count} of ${res.total} events`;
  }

  async function viewActivity(soft = false) {
    if (state.route !== 'activity') return;
    if (!soft) setLoading();
    try {
      const [a, b] = await Promise.all([api('/events?limit=300'), api('/subsystems')]);
      if (state.route !== 'activity') return;
      state.events = a.events || [];
      state.subsystems = b.subsystems || [];
      const v = view();
      v.innerHTML = `
        <div class="page-head">
          <div><h1 class="page-title">Activity</h1><p class="page-sub">Every control-plane operation is recorded here: launches, teardown, service probes, root actions, file writes and sign-ins.</p></div>
        </div>
        <section class="card">
          <div class="toolbar">
            <div class="toolbar-left">
              <div class="pill-tabs" id="activity-tabs">
                <button type="button" class="pill-tab ${state.activityStatus === 'all' ? 'active' : ''}" data-act-status="all">All</button>
                <button type="button" class="pill-tab ${state.activityStatus === 'ok' ? 'active' : ''}" data-act-status="ok">Success</button>
                <button type="button" class="pill-tab ${state.activityStatus === 'error' ? 'active' : ''}" data-act-status="error">Failed</button>
              </div>
            </div>
            <div class="toolbar-right">
              <div class="search-box">${icon('search')}<input id="activity-search" placeholder="Search events, targets…" value="${esc(state.activityQuery || '')}" autocomplete="off" spellcheck="false" /></div>
              <span class="dim" style="font-size:12px" id="activity-count"></span>
            </div>
          </div>
          <div class="table-wrap"><table class="data"><thead><tr><th>Time</th><th>Event</th><th>Subsystem</th><th>Target</th><th>Actor</th><th>Status</th><th>Detail</th></tr></thead><tbody id="activity-tbody"></tbody></table></div>
        </section>`;
      refreshActivityTable();
      v.onclick = (e) => {
        const tab = e.target.closest('[data-act-status]');
        if (!tab) return;
        state.activityStatus = tab.dataset.actStatus;
        $$('#activity-tabs .pill-tab').forEach((b) => b.classList.toggle('active', b === tab));
        refreshActivityTable();
      };
      v.oninput = (e) => {
        if (e.target && e.target.id === 'activity-search') { state.activityQuery = e.target.value; refreshActivityTable(); }
      };
      v.onchange = null; v.onsubmit = null;
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  // ---------------------------------------------------------------------------
  // Blueprints & deployments
  // ---------------------------------------------------------------------------

  function bpPreviewHTML(defn) {
    const ins = defn.instances || [], vols = defn.volumes || [];
    const q = defn.quota || {};
    const rows = ins.map((i) => `<tr>
      <td><span class="cell-main" style="font-size:12.6px">${esc(i.name)}</span><div class="cell-sub mono">${esc(i.node === 'linux' ? (i.image || '') : 'PowerShell · ' + (i.template || 'custom'))}</div></td>
      <td>${osChip(i.node, 'sm')}</td>
      <td><span class="mono" style="font-size:11.8px">${fmtCpu(i.cpu)} vCPU · ${fmtMB(i.memory_mb)}</span></td>
      <td>${i.publish_service ? `<span class="badge blue">${icon('globe')}${i.node === 'windows' && i.port == null ? 'auto port' : ':' + i.port}</span>` : '<span class="dim">internal</span>'}</td>
      <td>${i.health ? `<span class="badge teal">${icon('shield-check')}${i.health.kind === 'http' ? esc(i.health.path || '/') : 'TCP'}${i.health.auto_restart ? ' · auto-restart' : ''}</span>` : '<span class="dim">—</span>'}</td>
    </tr>`).join('');
    return `<div class="bp-preview">
      <div class="bp-quota-line">
        <span class="bp-chip">${icon('cpu')}${fmtCpu(q.quota_vcpu)} vCPU quota</span>
        <span class="bp-chip">${icon('memory-stick')}${fmtMB(q.quota_memory_mb)} quota</span>
        <span class="bp-chip">${icon('box')}${ins.length} / ${q.quota_instances ?? '—'} instances</span>
        <span class="bp-chip">${icon('hard-drive')}${vols.length} / ${q.quota_volumes ?? '—'} volumes</span>
      </div>
      <div class="table-wrap" style="margin-top:12px"><table class="data bp-preview-table"><thead><tr><th>Instance</th><th>Node</th><th>Size</th><th>Service</th><th>Health</th></tr></thead><tbody>${rows || '<tr><td colspan="5"><div class="table-empty">No instances defined.</div></td></tr>'}</tbody></table></div>
      ${vols.length ? `<div class="bp-vol-line">${icon('hard-drive')}<span>Volumes: ${vols.map((v) => `<code>${esc(v.name)}</code> <span class="dim">(${esc(v.node)})</span>`).join(', ')}</span></div>` : ''}
    </div>`;
  }

  function bpStats(defn) {
    const ins = defn.instances || [];
    const nodes = new Set(ins.map((i) => i.node));
    return {
      instances: ins.length, volumes: (defn.volumes || []).length,
      services: ins.filter((i) => i.publish_service).length,
      health: ins.filter((i) => i.health).length, crossOS: nodes.has('linux') && nodes.has('windows'),
    };
  }

  function blueprintCardHTML(bp) {
    const defn = bp.definition || {};
    const st = bpStats(defn);
    const q = defn.quota || {};
    return `<article class="card bp-card">
      <div class="bp-head">
        <div class="bp-ico ${bp.builtin ? 'builtin' : 'custom'}">${icon(bp.icon || 'blocks')}</div>
        <div style="min-width:0;flex:1">
          <div class="bp-title">${esc(bp.title)}</div>
          <div class="bp-badges"><span class="badge ${bp.builtin ? 'teal' : 'violet'}">${bp.builtin ? 'Built-in' : 'Custom'}</span><span class="badge gray">${esc(bp.category || 'Custom')}</span>${st.crossOS ? `<span class="badge amber">${icon('link-2')}Cross-OS</span>` : ''}</div>
        </div>
        <code class="bp-name" title="Blueprint name">${esc(bp.name)}</code>
      </div>
      <p class="bp-desc">${esc(bp.description || 'No description.')}</p>
      <div class="bp-chips">
        <span class="bp-chip">${icon('box')}${st.instances} instance${st.instances === 1 ? '' : 's'}</span>
        <span class="bp-chip">${icon('hard-drive')}${st.volumes} volume${st.volumes === 1 ? '' : 's'}</span>
        <span class="bp-chip">${icon('globe')}${st.services} service${st.services === 1 ? '' : 's'}</span>
        ${st.health ? `<span class="bp-chip">${icon('shield-check')}${st.health} health check${st.health === 1 ? '' : 's'}</span>` : ''}
        <span class="bp-chip">${icon('cpu')}${fmtCpu(q.quota_vcpu || 0)} vCPU · ${fmtMB(q.quota_memory_mb || 0)}</span>
      </div>
      <div class="bp-foot">
        <button type="button" class="btn btn-ghost btn-sm" data-bp-action="details" data-id="${esc(bp.id)}">${icon('file-code')}Blueprint JSON</button>
        ${bp.builtin ? '' : `<button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-bp-action="delete" data-id="${esc(bp.id)}" title="Delete custom blueprint" aria-label="Delete blueprint">${icon('trash-2')}</button>`}
        <button type="button" class="btn btn-primary btn-sm" style="margin-left:auto" data-bp-action="deploy" data-id="${esc(bp.id)}">${icon('play')}Deploy stack</button>
      </div>
    </article>`;
  }

  function deployStatusBadge(d) {
    const map = { succeeded: ['green', 'Succeeded', ''], failed: ['red', 'Failed', ''], deploying: ['blue', 'Deploying', 'pulse'] };
    const [cls, label, pulse] = map[d.status] || ['gray', d.status || 'Unknown', ''];
    return `<span class="badge ${cls}"><span class="dot ${cls === 'gray' ? '' : cls} ${pulse}"></span>${label}</span>`;
  }

  function drawBlueprints() {
    const v = view();
    const bps = state.blueprints || [];
    const deps = state.deployments || [];
    const depRows = deps.map((d) => `<tr>
      <td><div class="cell-stack"><div class="cell-main" style="display:flex;align-items:center;gap:6px"><span class="mono" style="font-size:11.8px">${esc(d.id)}</span>${d.rolled_back ? '<span class="badge amber">Rolled back</span>' : ''}${d.rollback_of ? '<span class="badge violet">Rollback</span>' : ''}</div><div class="cell-sub">${esc(d.blueprint_title || d.blueprint_name || 'Unknown blueprint')}${d.rollback_of ? ` · of ${esc(d.rollback_of)}` : ''}</div></div></td>
      <td><div class="cell-main" style="font-size:12.6px">${esc(d.subsystem_name)}</div><div class="cell-sub mono">${d.subsystem_id ? esc(d.subsystem_id) : 'no subsystem (cleaned up)'}</div></td>
      <td>${deployStatusBadge(d)}${d.error ? `<div class="cell-sub" style="max-width:230px;white-space:normal" title="${esc(d.error)}">${esc(truncate(d.error, 68))}</div>` : ''}</td>
      <td class="mono" style="font-size:11.8px;color:var(--text-2)">${d.duration_ms != null ? (d.duration_ms / 1000).toFixed(1) + ' s' : '—'}</td>
      <td style="white-space:nowrap;color:var(--text-3);font-size:12px"><span title="${esc(fmtFullDate(d.created_at))}">${esc(timeAgo(d.created_at))}</span></td>
      <td class="actions"><div class="cell-actions">
        <button type="button" class="btn btn-ghost btn-sm" data-bp-action="dep-view" data-id="${esc(d.id)}">${icon('file-code')}Config</button>
        ${d.status === 'succeeded' ? `<button type="button" class="btn btn-secondary btn-sm" data-bp-action="dep-rollback" data-id="${esc(d.id)}" title="Tear down and recreate this subsystem from the stored deployment definition">${icon('rotate-cw')}${d.rolled_back ? 'Redeploy' : 'Roll back'}</button>` : ''}
      </div></td>
    </tr>`).join('');

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Blueprints</h1><p class="page-sub">One-click cross-OS stacks. A blueprint describes a subsystem, volumes, instances, gateway services and health checks; every deploy is recorded and can be rolled back.</p></div>
        <div class="page-actions">
          <button type="button" class="btn btn-secondary" data-bp-action="new-json">${icon('file-code')}Import JSON</button>
          <button type="button" class="btn btn-primary" data-bp-action="save-subsystem">${icon('save')}Save subsystem as blueprint</button>
        </div>
      </div>
      <div class="notice info">${icon('info')}<div class="grow"><b>Deploy = new subsystem.</b> Each deploy provisions a fresh isolated environment with its own Docker network, Windows workspace, quotas and API key. <b>Roll back</b> tears that subsystem down and recreates it from the stored definition — runtime data written since the deploy is lost.</div></div>
      <div class="bp-grid">${bps.map(blueprintCardHTML).join('')}</div>
      <section class="card" style="margin-top:16px">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Deployment history</div><div class="card-sub">${deps.length} deployment${deps.length === 1 ? '' : 's'} · stored configs power rollback and redeploy</div></div></div>
        ${deps.length ? `<div class="table-wrap"><table class="data"><thead><tr><th>Deployment</th><th>Subsystem</th><th>Status</th><th>Duration</th><th>Created</th><th class="actions">Actions</th></tr></thead><tbody>${depRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('play')}</div><h3>No deployments yet</h3><p>Deploy one of the blueprints above and it will be tracked here with its stored definition.</p></div>`}
      </section>`;

    v.onclick = async (e) => {
      const b = e.target.closest('[data-bp-action]');
      if (!b) return;
      const action = b.dataset.bpAction;
      const bp = (state.blueprints || []).find((x) => x.id === b.dataset.id);
      const dep = (state.deployments || []).find((x) => x.id === b.dataset.id);
      if (action === 'new-json') { openBlueprintJsonModal(); return; }
      if (action === 'save-subsystem') { openSaveBlueprintModal(); return; }
      if (action === 'details' && bp) { openBlueprintDetailsModal(bp); return; }
      if (action === 'delete' && bp) {
        const ok = await confirmDialog({ title: `Delete blueprint "${bp.title}"?`, message: 'The custom blueprint is removed from the catalog. Existing subsystems and deployments are not affected.', confirmLabel: 'Delete blueprint', danger: true });
        if (!ok) return;
        try { await api(`/blueprints/${encodeURIComponent(bp.id)}`, { method: 'DELETE' }); toast(`Blueprint "${bp.title}" deleted`, 'success'); await viewBlueprints(true); } catch (err) { toast(err.message, 'error'); }
        return;
      }
      if (action === 'deploy' && bp) { openDeployBlueprintModal(bp); return; }
      if (action === 'dep-view' && dep) { openDeploymentViewModal(dep); return; }
      if (action === 'dep-rollback' && dep) { rollbackDeploymentFlow(dep); }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  async function viewBlueprints(soft = false) {
    if (state.route !== 'blueprints') return;
    if (!soft) setLoading();
    try {
      const [a, b, c] = await Promise.all([api('/blueprints'), api('/deployments?limit=60'), api('/subsystems')]);
      if (state.route !== 'blueprints') return;
      state.blueprints = a.blueprints || [];
      state.deployments = b.deployments || [];
      state.subsystems = c.subsystems || [];
      syncNav();
      drawBlueprints();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  function openBlueprintDetailsModal(bp) {
    openModal({
      title: `${icon(bp.icon || 'blocks')} ${esc(bp.title)}`,
      subtitle: `${bp.builtin ? 'Built-in blueprint' : 'Custom blueprint'} · <code style="font-family:var(--mono)">${esc(bp.name)}</code> · ${esc(bp.category || 'Custom')}`,
      size: 'wide',
      body: `<p style="font-size:13px;line-height:1.6;color:var(--text-2);margin-bottom:14px">${esc(bp.description || '')}</p>${bpPreviewHTML(bp.definition || {})}<div class="form-section-label" style="margin-top:16px">Definition JSON</div><pre class="log-pre" style="max-height:30vh">${esc(JSON.stringify(bp.definition || {}, null, 2))}</pre>`,
      footer: `<button type="button" class="btn btn-secondary" data-copy-target="#bp-json-pre" style="display:none"></button><button type="button" class="btn btn-secondary" data-close>Close</button><button type="button" class="btn btn-primary" id="bp-detail-deploy">${icon('play')}Deploy stack</button>`,
      onMount(el) {
        el.querySelector('#bp-detail-deploy').addEventListener('click', () => { closeModal(); openDeployBlueprintModal(bp); });
      },
    });
  }

  function openBlueprintJsonModal() {
    const tpl = {
      description: 'My custom stack', color: 'teal',
      quota: { quota_vcpu: 2, quota_memory_mb: 2048, quota_instances: 6, quota_volumes: 3 },
      volumes: [{ name: 'app-data', node: 'linux' }],
      instances: [{
        name: 'web', node: 'linux', image: 'nginx:alpine', template: 'nginx', command: '', cpu: 0.25, memory_mb: 256,
        port: 80, publish_service: true, volume: 'app-data', mount_path: '/usr/share/nginx/html', env: {},
        health: { kind: 'http', path: '/', expected_status: '2xx', interval_s: 15, timeout_s: 5, failure_threshold: 3, auto_restart: true, restart_cooldown_s: 60 },
      }],
    };
    const body = `<form id="bp-json-form" autocomplete="off" novalidate>
      <div class="form-error" id="bpj-error">${icon('triangle-alert')}<span></span></div>
      <div class="form-grid">
        <div class="field"><label for="bpj-name">Name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="bpj-name" placeholder="my-stack" maxlength="30" spellcheck="false" /></div>
        <div class="field"><label for="bpj-title">Title</label><input class="input" id="bpj-title" placeholder="My Stack" maxlength="70" /></div>
      </div>
      <div class="field"><label for="bpj-desc">Description <span class="opt">optional</span></label><input class="input" id="bpj-desc" maxlength="280" /></div>
      <div class="field"><label for="bpj-def">Definition JSON</label><textarea class="input input-mono" id="bpj-def" rows="13" spellcheck="false" style="min-height:230px;white-space:pre;overflow:auto">${esc(JSON.stringify(tpl, null, 2))}</textarea><div class="hint">Secrets are managed per subsystem and cannot be embedded. A Linux instance may reference a declared volume; Windows instances support template <b>echo</b> or <b>custom</b> plus a PowerShell command. Health checks are optional and require <b>publish_service: true</b>.</div></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="bpj-submit">${icon('plus')}Create blueprint</button></div>
    </form>`;
    openModal({
      title: 'Import blueprint JSON', subtitle: 'Define a reusable stack in JSON. It is validated before it enters the catalog.', size: 'wide', body,
      onMount(el) {
        const form = el.querySelector('#bp-json-form'); const errBox = el.querySelector('#bpj-error'); const submit = el.querySelector('#bpj-submit');
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const name = el.querySelector('#bpj-name').value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(name)) { showFormError(errBox, 'Blueprint name must be 2–30 lowercase letters, numbers or hyphens.'); return; }
          let definition;
          try { definition = JSON.parse(el.querySelector('#bpj-def').value); } catch (err) { showFormError(errBox, 'Definition JSON is not valid: ' + err.message); return; }
          setBtnBusy(submit, true);
          try {
            await api('/blueprints', { method: 'POST', body: { name, title: el.querySelector('#bpj-title').value.trim() || name, description: el.querySelector('#bpj-desc').value.trim(), category: 'Custom', icon: 'blocks', definition } });
            closeModal(); toast(`Blueprint "${name}" created`, 'success'); await viewBlueprints(true);
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
        setTimeout(() => el.querySelector('#bpj-name').focus(), 40);
      },
    });
  }

  function openSaveBlueprintModal() {
    const subs = state.subsystems || [];
    if (!subs.length) { toast('No subsystems exist yet', 'info'); return; }
    const opts = subs.map((s) => `<option value="${esc(s.id)}">${esc(s.name)} · ${s.usage.instances} instance(s), ${s.usage.volumes} volume(s)</option>`).join('');
    const body = `<form id="bpf-form" autocomplete="off" novalidate>
      <div class="form-error" id="bpf-error">${icon('triangle-alert')}<span></span></div>
      <div class="field"><label for="bpf-sub">Subsystem to capture</label><select class="input" id="bpf-sub">${opts}</select></div>
      <div class="form-grid">
        <div class="field"><label for="bpf-name">Blueprint name</label><input class="input input-mono" id="bpf-name" maxlength="30" spellcheck="false" /></div>
        <div class="field"><label for="bpf-title">Title</label><input class="input" id="bpf-title" maxlength="70" /></div>
      </div>
      <div class="field"><label for="bpf-desc">Description <span class="opt">optional</span></label><input class="input" id="bpf-desc" placeholder="Shown in the blueprint catalog" maxlength="280" /></div>
      <div class="form-inline-note">${icon('info')}<div>Captures volumes, instances, runtime image/command, environment variables, gateway publishing and health-check settings. <b>Secrets are never exported.</b> The blueprint’s subsystem description is copied from the source subsystem.</div></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="bpf-submit">${icon('save')}Save blueprint</button></div>
    </form>`;
    openModal({
      title: 'Save subsystem as blueprint', subtitle: 'Turn a working environment into a reusable stack template.', body,
      onMount(el) {
        const form = el.querySelector('#bpf-form'); const errBox = el.querySelector('#bpf-error'); const submit = el.querySelector('#bpf-submit');
        const subSel = el.querySelector('#bpf-sub'), nameEl = el.querySelector('#bpf-name'), titleEl = el.querySelector('#bpf-title');
        const prefill = () => {
          const sub = subs.find((s) => s.id === subSel.value);
          if (!sub) return;
          nameEl.value = `${sub.name}-blueprint`.slice(0, 30).replace(/-+$/, '');
          titleEl.value = `${sub.name} blueprint`.slice(0, 70);
          el.querySelector('#bpf-desc').value = '';
        };
        subSel.addEventListener('change', prefill); prefill();
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const name = nameEl.value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(name)) { showFormError(errBox, 'Blueprint name must be 2–30 lowercase letters, numbers or hyphens.'); return; }
          setBtnBusy(submit, true);
          try {
            const body = { name, title: titleEl.value.trim() || name };
            const desc = el.querySelector('#bpf-desc').value.trim(); if (desc) body.description = desc;
            await api(`/blueprints/from-subsystem/${subSel.value}`, { method: 'POST', body });
            closeModal(); toast(`Blueprint "${name}" saved`, 'success'); await viewBlueprints(true);
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
        setTimeout(() => nameEl.focus(), 40);
      },
    });
  }

  function openDeployBlueprintModal(bp) {
    const defn = bp.definition || {};
    const existingNames = new Set((state.subsystems || []).map((s) => s.name));
    let candidate = bp.name;
    let n = 1;
    while (existingNames.has(candidate)) { n += 1; candidate = `${bp.name}-${n}`.slice(0, 30).replace(/-+$/, ''); }
    const body = `<form id="dep-form" autocomplete="off" novalidate>
      <div class="form-error" id="dep-error">${icon('triangle-alert')}<span></span></div>
      <div class="form-grid">
        <div class="field"><label for="dep-name">New subsystem name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="dep-name" value="${esc(candidate)}" maxlength="30" spellcheck="false" /></div>
        <div class="field"><label for="dep-cidr">Network CIDR <span class="opt">optional · auto</span></label><input class="input input-mono" id="dep-cidr" placeholder="Auto-pick, e.g. 172.30.5.0/24" spellcheck="false" /></div>
      </div>
      <div class="field"><label for="dep-desc">Subsystem description</label><input class="input" id="dep-desc" maxlength="280" value="${esc(defn.description || bp.description || '')}" /></div>
      ${bpPreviewHTML(defn)}
      <div class="form-inline-note" style="margin-top:14px">${icon('info')}<div>Deploy creates the subsystem, volumes, instances and gateway routes sequentially. If any step fails, everything created in this attempt is torn down automatically and the failure is kept in deployment history. The new subsystem’s API key is shown once when the deploy completes.</div></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="dep-submit">${icon('play')}Deploy ${esc(bp.title)}</button></div>
    </form>`;
    openModal({
      title: `Deploy ${esc(bp.title)}`, subtitle: 'One-click stack: a new subsystem with real Linux/Windows workloads and gateway routes.', size: 'wide', body,
      onMount(el) {
        const form = el.querySelector('#dep-form'); const errBox = el.querySelector('#dep-error'); const submit = el.querySelector('#dep-submit');
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const name = el.querySelector('#dep-name').value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(name)) { showFormError(errBox, 'Subsystem name must be 2–30 lowercase letters, numbers or hyphens.'); return; }
          const payload = { subsystem_name: name, description: el.querySelector('#dep-desc').value.trim() };
          const cidr = el.querySelector('#dep-cidr').value.trim(); if (cidr) payload.cidr = cidr;
          setBtnBusy(submit, true);
          try {
            const dep = await api(`/blueprints/${encodeURIComponent(bp.id)}/deploy`, { method: 'POST', body: payload });
            closeModal();
            toast(`${bp.title} deployed as subsystem "${dep.subsystem_name}"`, 'success');
            showApiKeyModal({ id: dep.subsystem_id, name: dep.subsystem_name }, dep.api_key, {
              title: `Deployment succeeded — API key for ${dep.subsystem_name}`,
              subtitle: 'Your stack is live. Copy this subsystem API key now — it is shown only once. Use it with X-API-Key on any gateway route in this subsystem.',
              onDone: () => refreshCurrent(),
            });
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); refreshCurrent(); }
        });
        setTimeout(() => { const n = el.querySelector('#dep-name'); n.focus(); n.select(); }, 40);
      },
    });
  }

  function openDeploymentViewModal(dep) {
    const summary = `<div class="info-rows" style="margin-bottom:12px">
      <div class="info-row"><span class="k">Deployment</span><span class="v mono">${esc(dep.id)}</span></div>
      <div class="info-row"><span class="k">Blueprint</span><span class="v">${esc(dep.blueprint_title || dep.blueprint_name || '—')}</span></div>
      <div class="info-row"><span class="k">Subsystem</span><span class="v">${esc(dep.subsystem_name)} ${dep.subsystem_id ? `<span class="mono dim">(${esc(dep.subsystem_id)})</span>` : ''}</span></div>
      <div class="info-row"><span class="k">Status</span><span class="v">${deployStatusBadge(dep)} ${dep.rolled_back ? '<span class="badge amber">Rolled back</span>' : ''}${dep.rollback_of ? `<span class="badge violet">Rollback of ${esc(dep.rollback_of)}</span>` : ''}</span></div>
      ${dep.error ? `<div class="info-row"><span class="k">Error</span><span class="v" style="color:#fecdd3">${esc(dep.error)}</span></div>` : ''}
      <div class="info-row"><span class="k">Duration</span><span class="v">${dep.duration_ms != null ? (dep.duration_ms / 1000).toFixed(2) + ' s' : '—'}</span></div>
      <div class="info-row"><span class="k">Created</span><span class="v">${esc(fmtFullDate(dep.created_at))}</span></div>
    </div>`;
    openModal({
      title: `${icon('file-code')} Deployment ${esc(dep.id)}`,
      subtitle: 'Stored definition used for rollback and redeploy, plus the recorded result.',
      size: 'wide',
      body: `${summary}<div class="form-section-label">Stored definition</div><pre class="log-pre" id="dep-config-pre" style="max-height:26vh">${esc(JSON.stringify(dep.definition || {}, null, 2))}</pre><div class="form-section-label" style="margin-top:14px">Recorded result</div><pre class="log-pre" style="max-height:24vh">${esc(JSON.stringify(dep.result || {}, null, 2))}</pre>`,
      footer: `<button type="button" class="btn btn-secondary" data-copy-target="#dep-config-pre">${icon('copy')}Copy definition JSON</button><button type="button" class="btn btn-primary" data-close>Close</button>`,
    });
  }

  async function rollbackDeploymentFlow(dep) {
    if (!dep) return;
    const ok = await confirmDialog({
      title: `Roll back "${dep.blueprint_title}" in ${dep.subsystem_name}?`,
      message: `Stratos tears down the current subsystem <b>${esc(dep.subsystem_name)}</b> — instances, services, volumes, secrets and their data — then recreates it from the stored definition of <code style="font-family:var(--mono);font-size:11.5px">${esc(dep.id)}</code>.`,
      detail: 'Runtime data written since the deploy is lost unless you have backups. The gateway API key changes. If the subsystem was already deleted, rollback simply recreates it.',
      confirmLabel: dep.rolled_back ? 'Redeploy from this definition' : 'Roll back & recreate', danger: true,
    });
    if (!ok) return;
    try {
      const res = await api(`/deployments/${dep.id}/rollback`, { method: 'POST' });
      toast(`${res.blueprint_title} rolled back into "${res.subsystem_name}"`, 'success');
      showApiKeyModal({ id: res.subsystem_id, name: res.subsystem_name }, res.api_key, {
        title: `Rollback complete — API key for ${res.subsystem_name}`,
        subtitle: 'The subsystem was recreated from the stored deployment. Copy its new API key now — it is shown only once.',
        onDone: () => refreshCurrent(),
      });
    } catch (err) { toast(err.message, 'error'); }
  }

  // ---------------------------------------------------------------------------
  // Secrets vault
  // ---------------------------------------------------------------------------

  function openSecretModal(secret = null, opts = {}) {
    const isEdit = !!secret;
    const subs = state.subsystems || [];
    if (!isEdit && !subs.length) { toast('Create a subsystem before adding secrets', 'info'); return; }
    const rotateMode = isEdit && opts.rotate;
    const subOpts = subs.map((s) => `<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.id)}</option>`).join('');
    const body = `<form id="secret-form" autocomplete="off" novalidate>
      <div class="form-error" id="secret-error">${icon('triangle-alert')}<span></span></div>
      ${isEdit
        ? `<div class="info-rows" style="margin-bottom:14px"><div class="info-row"><span class="k">Secret</span><span class="v"><span class="mono">${esc(secret.name)}</span> <span class="dim">· ${esc(secret.subsystem_name || '')}</span></span></div></div>`
        : `<div class="form-grid"><div class="field"><label for="sec-sub">Subsystem</label><select class="input" id="sec-sub">${subOpts}</select></div><div class="field"><label for="sec-name">Name <span class="opt">env-var style</span></label><input class="input input-mono" id="sec-name" placeholder="API_TOKEN" maxlength="64" spellcheck="false" /></div></div>`}
      <div class="field"><label for="sec-value">${isEdit ? (rotateMode ? 'New value' : 'New value <span class="opt">optional — leave blank to keep</span>') : 'Value'}</label>
        <div class="input-wrap"><input class="input input-mono" id="sec-value" type="password" autocomplete="new-password" placeholder="${isEdit ? 'Enter a new value to rotate…' : 'Super-secret value'}" /><button type="button" class="pw-toggle" id="sec-show">Show</button></div>
        <div class="hint">Encrypted with the vault key before it touches SQLite. It is never returned by the API after saving.</div></div>
      <div class="field"><label for="sec-desc">Description <span class="opt">optional</span></label><input class="input" id="sec-desc" maxlength="240" placeholder="What uses this secret?" value="${isEdit ? esc(secret.description || '') : ''}" /></div>
      ${isEdit ? `<div class="form-inline-note">${icon('info')}<div>Rotating changes the value for <b>future launches and restarts that re-inject secrets</b>. Already-running containers and processes keep the value they started with. Rotate the workload to pick up the new value.</div></div>` : `<div class="form-inline-note">${icon('lock')}<div>Secrets are injected into Linux containers and Windows processes as environment variables with the secret’s name. Explicit environment variables with the same name override the secret.</div></div>`}
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="secret-submit">${icon(isEdit ? 'save' : 'plus')}${isEdit ? (rotateMode ? 'Rotate value' : 'Save changes') : 'Store secret'}</button></div>
    </form>`;
    openModal({
      title: isEdit ? (rotateMode ? `Rotate ${esc(secret.name)}` : `Edit ${esc(secret.name)}`) : 'New secret',
      subtitle: isEdit ? 'Update the encrypted value and/or description.' : 'Store a write-only, encrypted value scoped to one subsystem.',
      body,
      onMount(el) {
        const form = el.querySelector('#secret-form'); const errBox = el.querySelector('#secret-error'); const submit = el.querySelector('#secret-submit');
        const valueEl = el.querySelector('#sec-value'); const showBtn = el.querySelector('#sec-show');
        showBtn.addEventListener('click', () => { const show = valueEl.type === 'password'; valueEl.type = show ? 'text' : 'password'; showBtn.textContent = show ? 'Hide' : 'Show'; });
        const nameEl = el.querySelector('#sec-name');
        if (nameEl) nameEl.addEventListener('input', () => {
          let v = nameEl.value.toUpperCase().replace(/[^A-Z0-9_]/g, '_');
          if (v && /^[0-9]/.test(v)) v = '_' + v;
          if (v !== nameEl.value) nameEl.value = v;
        });
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const value = valueEl.value; const description = el.querySelector('#sec-desc').value.trim();
          if (isEdit) {
            const body = {};
            if (value) body.value = value;
            if (description !== (secret.description || '')) body.description = description;
            if (rotateMode && !value) { showFormError(errBox, 'Enter a new value to rotate this secret.'); return; }
            if (!('value' in body) && !('description' in body)) { closeModal(); return; }
            setBtnBusy(submit, true);
            try {
              await api(`/secrets/${secret.id}`, { method: 'PATCH', body });
              closeModal(); toast(`Secret "${secret.name}" ${'value' in body ? 'rotated' : 'updated'}`, 'success'); await refreshCurrent();
            } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
          } else {
            const name = nameEl.value.trim();
            if (!/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(name)) { showFormError(errBox, 'Secret name must start with a letter or underscore and contain only letters, numbers and underscores.'); return; }
            if (!value) { showFormError(errBox, 'Enter a value to store.'); return; }
            setBtnBusy(submit, true);
            try {
              await api('/secrets', { method: 'POST', body: { subsystem_id: el.querySelector('#sec-sub').value, name, value, description } });
              closeModal(); toast(`Secret "${name}" stored encrypted`, 'success'); await refreshCurrent();
            } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
          }
        });
        setTimeout(() => { if (rotateMode) valueEl.focus(); else if (nameEl) nameEl.focus(); else valueEl.focus(); }, 40);
      },
    });
  }

  async function viewSecrets(soft = false) {
    if (state.route !== 'secrets') return;
    if (!soft) setLoading();
    try {
      const [a, b] = await Promise.all([api('/secrets'), api('/subsystems')]);
      if (state.route !== 'secrets') return;
      state.secrets = a.secrets || [];
      state.subsystems = b.subsystems || [];
      syncNav();
      drawSecrets();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  function drawSecrets() {
    const v = view();
    const all = state.secrets || [];
    const subs = state.subsystems || [];
    const filter = state.secretFilter || 'all';
    if (filter !== 'all' && !subs.some((s) => s.id === filter)) state.secretFilter = 'all';
    const activeFilter = state.secretFilter || 'all';
    const rows = all.filter((s) => activeFilter === 'all' || s.subsystem_id === activeFilter);
    const tabs = [{ id: 'all', name: 'All', n: all.length }].concat(subs.map((s) => ({ id: s.id, name: s.name, n: all.filter((x) => x.subsystem_id === s.id).length })))
      .map((t) => `<button type="button" class="pill-tab ${activeFilter === t.id ? 'active' : ''}" data-secret-filter="${esc(t.id)}">${esc(t.name)}<span class="n">${t.n}</span></button>`).join('');

    const table = rows.length ? `<div class="table-wrap"><table class="data">
      <thead><tr><th>Secret</th><th>Subsystem</th><th>Value</th><th>Updated</th><th>Used by</th><th class="actions">Actions</th></tr></thead>
      <tbody>${rows.map((s) => {
        const sc = hexForSubsystem(s.subsystem_id);
        return `<tr>
          <td><div class="cell-entity"><span class="file-ico code">${icon('key-round')}</span><div class="cell-stack"><div class="cell-main mono" style="font-size:12.8px">${esc(s.name)}</div><div class="cell-sub">${s.description ? esc(s.description) : '<span class="dim">No description</span>'}</div></div></div></td>
          <td><span style="display:inline-flex;align-items:center;gap:6px"><span style="width:8px;height:8px;border-radius:3px;background:${sc};flex:none"></span>${esc(s.subsystem_name || '—')}</span></td>
          <td><span class="secret-mask">${icon('lock')}••••••••</span></td>
          <td><span style="font-size:12.2px;color:var(--text-2);white-space:nowrap" title="${esc(fmtFullDate(s.updated_at))}">${esc(timeAgo(s.updated_at))}</span><div class="cell-sub" title="Last rotated ${esc(fmtFullDate(s.rotated_at || s.updated_at))}">rotated ${esc(timeAgo(s.rotated_at || s.updated_at))}</div></td>
          <td>${s.used_by ? `<span class="badge violet">${s.used_by} instance${s.used_by === 1 ? '' : 's'}</span>` : '<span class="dim">Not injected</span>'}</td>
          <td class="actions"><div class="cell-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-secret-action="rotate" data-id="${esc(s.id)}">${icon('rotate-cw')}Rotate</button>
            <button type="button" class="btn btn-ghost btn-icon btn-sm" data-secret-action="edit" data-id="${esc(s.id)}" title="Edit description" aria-label="Edit secret">${icon('pencil')}</button>
            <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-secret-action="delete" data-id="${esc(s.id)}" title="Delete secret" aria-label="Delete secret">${icon('trash-2')}</button>
          </div></td>
        </tr>`;
      }).join('')}</tbody></table></div>` : all.length
        ? `<div class="table-empty">No secrets in this subsystem. <button type="button" class="btn btn-ghost btn-sm" data-secret-filter="all">Show all</button></div>`
        : `<div class="empty">
            <div class="empty-ico">${icon('key-round')}</div>
            <h3>No secrets stored yet</h3>
            <p>Store tokens, passwords and API keys encrypted at rest. Secrets are write-only, scoped to one subsystem, and injected into instances at launch as environment variables.</p>
            <button type="button" class="btn btn-primary" data-action="new-secret">${icon('plus')}New secret</button>
          </div>`;

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Secrets</h1><p class="page-sub">Encrypted, write-only values for your workloads. The database only holds ciphertext; values are decrypted in memory when an instance launches.</p></div>
        <div class="page-actions"><button type="button" class="btn btn-primary" data-action="new-secret">${icon('plus')}New secret</button></div>
      </div>
      <div class="notice info">${icon('lock')}<div class="grow"><b>How injection works:</b> attach secrets in the Launch instance dialog. They become environment variables named after the secret. Rotating a secret updates future launches and restarts that re-inject it; running workloads keep their copy. Blueprints and exports never include secrets.</div></div>
      <section class="card">
        <div class="toolbar"><div class="toolbar-left"><div class="pill-tabs">${tabs}</div></div><div class="toolbar-right"><span class="dim" style="font-size:12px">${rows.length} of ${all.length} secret${all.length === 1 ? '' : 's'} · AES-128-CBC + HMAC via Fernet</span></div></div>
        ${table}
      </section>`;

    v.onclick = async (e) => {
      const tab = e.target.closest('[data-secret-filter]');
      if (tab) { state.secretFilter = tab.dataset.secretFilter || 'all'; drawSecrets(); return; }
      if (e.target.closest('[data-action="new-secret"]')) { openSecretModal(); return; }
      const b = e.target.closest('[data-secret-action]');
      if (!b) return;
      const sec = (state.secrets || []).find((x) => x.id === b.dataset.id);
      if (!sec) return;
      if (b.dataset.secretAction === 'rotate') openSecretModal(sec, { rotate: true });
      else if (b.dataset.secretAction === 'edit') openSecretModal(sec);
      else if (b.dataset.secretAction === 'delete') {
        const ok = await confirmDialog({
          title: `Delete secret "${sec.name}"?`, message: 'The encrypted value is removed permanently. Running workloads keep their injected copy, but future launches can no longer select this secret.',
          confirmLabel: 'Delete secret', danger: true,
        });
        if (!ok) return;
        try { await api(`/secrets/${sec.id}`, { method: 'DELETE' }); toast(`Secret "${sec.name}" deleted`, 'success'); await viewSecrets(true); } catch (err) { toast(err.message, 'error'); }
      }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  // ---------------------------------------------------------------------------
  // Health checks, incidents & alerts
  // ---------------------------------------------------------------------------

  const ALERT_TYPE_META = {
    webhook: { label: 'Webhook', icon: 'link-2', hint: 'HTTP POST with JSON {source, title, message, text, time} to any URL.' },
    slack: { label: 'Slack', icon: 'workflow', hint: 'Slack incoming webhook URL. Sends {"text": …}.' },
    discord: { label: 'Discord', icon: 'workflow', hint: 'Discord channel webhook URL. Sends {"content": …}.' },
    telegram: { label: 'Telegram', icon: 'globe', hint: 'Bot token from @BotFather and the target chat id.' },
    ntfy: { label: 'ntfy', icon: 'wifi', hint: 'Topic URL such as https://ntfy.sh/my-topic. Title goes in a header.' },
  };
  const ALERT_EVENT_LABELS = {
    all: 'All events', 'service.down': 'Service down', 'service.recovered': 'Recovered', 'auto.restart': 'Auto-restart',
    'job.failed': 'Job failed', 'job.succeeded': 'Job succeeded', 'deployment.succeeded': 'Deploy succeeded',
    'deployment.failed': 'Deploy failed', 'deployment.rollback': 'Rollback', 'backup.restore': 'Restore',
    'build.succeeded': 'Build succeeded', 'build.failed': 'Build failed',
  };
  const INCIDENT_META = {
    'service.down': { label: 'Service down', icon: 'triangle-alert', tone: 'error' },
    'service.recovered': { label: 'Service recovered', icon: 'circle-check', tone: 'ok' },
    'auto.restart': { label: 'Instance auto-restarted', icon: 'rotate-cw', tone: 'warn' },
    'auto.restart_failed': { label: 'Auto-restart failed', icon: 'x', tone: 'error' },
  };

  function healthStatusBadge(h) {
    if (!h.enabled) return `<span class="badge gray"><span class="dot"></span>Disabled</span>`;
    const map = {
      healthy: ['green', 'Healthy', 'pulse'], unhealthy: ['red', 'Unhealthy', ''], degraded: ['amber', 'Failing', ''],
      paused: ['gray', 'Paused', ''], restarting: ['violet', 'Restarting', 'pulse'], pending: ['blue', 'Pending', 'pulse'],
    };
    const [cls, label, pulse] = map[h.last_status] || ['gray', h.last_status || 'Unknown', ''];
    return `<span class="badge ${cls}"><span class="dot ${cls === 'gray' ? '' : cls} ${pulse}"></span>${label}</span>`;
  }

  function alertEventsBadges(events) {
    const list = Array.isArray(events) && events.length ? events : ['all'];
    return list.map((ev) => `<span class="badge ${ev === 'all' ? 'amber' : 'gray'}">${esc(ALERT_EVENT_LABELS[ev] || ev)}</span>`).join('');
  }

  function drawHealth() {
    const v = view();
    const tab = state.healthTab === 'alerts' ? 'alerts' : 'checks';
    const checks = state.healthChecks || [];
    const incidents = state.healthIncidents || [];
    const channels = state.alertChannels || [];
    const deliveries = state.alertDeliveries || [];
    const alertEvents = state.alertEvents || ['all'];
    const healthy = checks.filter((h) => h.enabled && h.last_status === 'healthy').length;
    const failing = checks.filter((h) => h.enabled && ['unhealthy', 'degraded'].includes(h.last_status)).length;
    const armed = checks.filter((h) => h.enabled && h.auto_restart).length;
    const paused = checks.filter((h) => !h.enabled || h.last_status === 'paused').length;

    const tabs = `<div class="pill-tabs">
      <button type="button" class="pill-tab ${tab === 'checks' ? 'active' : ''}" data-health-tab="checks">${icon('activity')}Checks &amp; incidents<span class="n">${checks.length}</span></button>
      <button type="button" class="pill-tab ${tab === 'alerts' ? 'active' : ''}" data-health-tab="alerts">${icon('zap')}Alert channels<span class="n">${channels.length}</span></button>
    </div>`;

    let content = '';
    if (tab === 'checks') {
      const checkRows = checks.map((h) => `<tr>
        <td><div class="cell-stack"><div class="cell-main" style="display:flex;align-items:center;gap:6px">${esc(h.service_name)}${osChip(h.target_node, 'sm')}</div><div class="cell-sub">${esc(h.instance_name)} · ${esc(h.subsystem_name)} <span class="mono">(${esc(h.subsystem_id)})</span></div></div></td>
        <td><span class="badge ${h.kind === 'http' ? 'teal' : 'violet'}">${h.kind === 'http' ? `HTTP ${esc(h.path)}` : 'TCP connect'}</span><div class="cell-sub">${h.kind === 'http' ? `expect ${esc(h.expected_status)}` : 'port open'} · every ${h.interval_s}s · timeout ${h.timeout_s}s</div></td>
        <td>${healthStatusBadge(h)}<div class="cell-sub" style="max-width:260px;white-space:normal" title="${esc(h.last_detail || '')}">${esc(truncate(h.last_detail || 'No probe yet', 60))}</div>${h.consecutive_failures ? `<div class="cell-sub" style="color:${h.consecutive_failures >= h.failure_threshold ? '#fda4af' : '#fde68a'}">${h.consecutive_failures}/${h.failure_threshold} consecutive failure${h.consecutive_failures === 1 ? '' : 's'}</div>` : ''}</td>
        <td><div class="cell-main" style="font-size:12.2px;white-space:nowrap">${h.last_checked_at ? esc(timeAgo(h.last_checked_at)) : '<span class="dim">never</span>'}</div><div class="cell-sub">${h.last_latency_ms != null && h.last_checked_at ? `${fmtNum(h.last_latency_ms, 1)} ms${h.last_code ? ' · code ' + h.last_code : ''}` : `${h.total_checks} probe${h.total_checks === 1 ? '' : 's'} total`}</div></td>
        <td>${h.auto_restart ? `<span class="badge violet">${icon('rotate-cw')}Armed</span><div class="cell-sub">after ${h.failure_threshold} fail · cooldown ${h.restart_cooldown_s}s</div>` : '<span class="dim" style="font-size:12.2px">Notify only</span>'}</td>
        <td class="actions"><div class="cell-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-hc-action="run" data-id="${esc(h.id)}" title="Probe this service right now">${icon('zap')}Run now</button>
          <button type="button" class="btn btn-ghost btn-icon btn-sm" data-hc-action="edit" data-id="${esc(h.id)}" title="Configure check" aria-label="Configure check">${icon('pencil')}</button>
        </div></td>
      </tr>`).join('');

      const incidentRows = incidents.slice(0, 18).map((inc) => {
        const meta = INCIDENT_META[inc.kind] || { label: inc.kind, icon: 'activity', tone: '' };
        return `<div class="feed-item">
          <div class="feed-ico ${meta.tone}">${icon(meta.icon)}</div>
          <div class="feed-main"><div class="feed-title">${esc(meta.label)} <span>· ${esc(inc.service_name || 'service')}${inc.subsystem_id ? ' · ' + esc(inc.subsystem_id) : ''}</span></div><div class="feed-detail">${esc(inc.detail || '')}</div></div>
          <div class="feed-time" title="${esc(fmtFullDate(inc.ts))}">${esc(timeAgo(inc.ts))}</div>
        </div>`;
      }).join('');

      content = `
        <div class="stats-grid">
          ${statCard('activity', 'Healthy checks', String(healthy), `of ${checks.length} configured`, '#34d399')}
          ${statCard('triangle-alert', 'Failing now', String(failing), failing ? 'below threshold or down' : 'no failing probes', '#fb7185')}
          ${statCard('rotate-cw', 'Self-healing armed', String(armed), 'auto-restart on threshold', '#a78bfa')}
          ${statCard('clock', 'Paused / disabled', String(paused), 'stopped instances or disabled checks', '#fbbf24')}
        </div>
        <section class="card" style="margin-bottom:14px">
          <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Health checks</div><div class="card-sub">Probes run from the Linux node on each check’s interval. Failures at the threshold raise incidents and alerts; auto-restart brings crashed instances back.</div></div></div>
          ${checks.length ? `<div class="table-wrap"><table class="data"><thead><tr><th>Service</th><th>Probe</th><th>Status</th><th>Last probe</th><th>Auto-restart</th><th class="actions">Actions</th></tr></thead><tbody>${checkRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('activity')}</div><h3>No health checks yet</h3><p>Every gateway service gets a health check automatically when it is registered or deployed.</p></div>`}
        </section>
        <section class="card">
          <div class="card-head"><div><div class="card-title">Incident timeline</div><div class="card-sub">Outages, recoveries and self-healing actions</div></div><span class="badge gray">${incidents.length} recent</span></div>
          <div class="card-body" style="padding-top:14px">${incidentRows ? `<div class="feed">${incidentRows}</div>` : `<div class="empty sm" style="padding:22px 10px"><div class="empty-ico">${icon('shield-check')}</div><h3>No incidents recorded</h3><p>When a service fails its threshold, the timeline shows the outage, any auto-restart and the recovery.</p></div>`}</div>
        </section>`;
    } else {
      const channelCards = channels.map((ch) => {
        const meta = ALERT_TYPE_META[ch.type] || { label: ch.type, icon: 'zap', hint: '' };
        const cfg = ch.config_masked || {};
        const target = ch.type === 'telegram' ? `token ${esc(cfg.bot_token || '••••')} · chat ${esc(cfg.chat_id || '—')}` : esc(cfg.url || '—');
        return `<article class="card alert-card ${ch.enabled ? '' : 'off'}">
          <div class="alert-head">
            <div class="bp-ico ${ch.enabled ? 'builtin' : 'off'}">${icon(meta.icon)}</div>
            <div style="min-width:0;flex:1"><div class="bp-title">${esc(ch.name)}</div><div class="bp-badges"><span class="badge ${ch.enabled ? 'green' : 'gray'}"><span class="dot ${ch.enabled ? 'green' : ''}"></span>${ch.enabled ? 'Enabled' : 'Disabled'}</span><span class="badge blue">${esc(meta.label)}</span></div></div>
          </div>
          <div class="alert-target mono" title="Credentials are stored encrypted">${icon('lock')}<span class="truncate">${target}</span></div>
          <div class="alert-events">${alertEventsBadges(ch.events)}</div>
          <div class="hint" style="margin-top:0">${esc(meta.hint)}</div>
          <div class="sub-foot" style="margin-top:12px">
            <span class="sub-foot-info">Updated ${esc(timeAgo(ch.updated_at))}</span>
            <div class="sub-foot-actions">
              <button type="button" class="btn btn-secondary btn-sm" data-alert-action="test" data-id="${esc(ch.id)}">${icon('zap')}Test</button>
              <button type="button" class="btn btn-ghost btn-icon btn-sm" data-alert-action="edit" data-id="${esc(ch.id)}" title="Edit channel" aria-label="Edit channel">${icon('pencil')}</button>
              <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-alert-action="delete" data-id="${esc(ch.id)}" title="Delete channel" aria-label="Delete channel">${icon('trash-2')}</button>
            </div>
          </div>
        </article>`;
      }).join('');

      const deliveryRows = deliveries.slice(0, 30).map((d) => `<tr>
        <td style="white-space:nowrap"><div class="feed-time"><span class="rel" title="${esc(fmtFullDate(d.ts))}">${esc(timeAgo(d.ts))}</span></div></td>
        <td><span class="cell-main" style="font-size:12.4px">${esc(d.channel_name || '—')}</span><div class="cell-sub">${esc(d.channel_type || '')}</div></td>
        <td><span class="badge gray">${esc(ALERT_EVENT_LABELS[d.event] || d.event || '—')}</span></td>
        <td><div class="cell-sub" style="white-space:normal;max-width:260px">${esc(d.title || '—')}</div></td>
        <td><span class="badge ${d.status === 'ok' ? 'green' : 'red'}"><span class="dot ${d.status === 'ok' ? 'green' : 'red'}"></span>${d.status === 'ok' ? 'Delivered' : 'Failed'}</span></td>
        <td><div class="cell-sub" style="white-space:normal;max-width:260px">${esc(d.detail || '—')}</div></td>
      </tr>`).join('');

      content = `
        <div class="notice info">${icon('zap')}<div class="grow"><b>Alerts fire automatically</b> when health checks hit their failure threshold, auto-restart succeeds or fails, scheduled jobs fail/succeed, deployments finish or fail, rollbacks complete, and backups are restored. Channel credentials are encrypted with the same vault key as secrets.</div><button type="button" class="btn btn-primary btn-sm" data-alert-action="new">${icon('plus')}Add channel</button></div>
        ${channels.length ? `<div class="alert-grid">${channelCards}</div>` : `<div class="card"><div class="empty"><div class="empty-ico">${icon('zap')}</div><h3>No alert channels</h3><p>Connect a generic webhook, Slack, Discord, Telegram or ntfy to get notified about downtime, auto-restarts, failed jobs and deployments.</p><button type="button" class="btn btn-primary" data-alert-action="new">${icon('plus')}Add alert channel</button></div></div>`}
        <section class="card" style="margin-top:14px">
          <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Delivery log</div><div class="card-sub">Every attempt is recorded with its result — failed deliveries never disappear silently</div></div><span class="badge gray">${deliveries.length} recent</span></div>
          ${deliveryRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>Time</th><th>Channel</th><th>Event</th><th>Title</th><th>Status</th><th>Detail</th></tr></thead><tbody>${deliveryRows}</tbody></table></div>` : `<div class="empty sm"><div class="empty-ico">${icon('clock')}</div><h3>No deliveries yet</h3><p>Use <b>Test</b> on a channel to send a first notification; its result appears here.</p></div>`}
        </section>`;
    }

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Health &amp; alerts</h1><p class="page-sub">Scheduled HTTP/TCP probes, self-healing restarts, an incident timeline and multi-channel notifications.</p></div>
        <div class="page-actions">${tab === 'alerts' ? `<button type="button" class="btn btn-primary" data-alert-action="new">${icon('plus')}Add channel</button>` : `<span class="dim" style="font-size:12px;display:inline-flex;align-items:center;gap:6px"><span class="dot green pulse"></span>Worker polling every 2s</span>`}</div>
      </div>
      <div class="toolbar" style="border:0;padding:0 0 14px;background:transparent">${tabs}</div>
      ${content}`;

    v.onclick = async (e) => {
      const tabBtn = e.target.closest('[data-health-tab]');
      if (tabBtn) { state.healthTab = tabBtn.dataset.healthTab; drawHealth(); return; }
      const hc = e.target.closest('[data-hc-action]');
      if (hc) {
        const check = (state.healthChecks || []).find((x) => x.id === hc.dataset.id);
        if (!check) return;
        if (hc.dataset.hcAction === 'edit') { openHealthCheckModal(check); return; }
        if (hc.dataset.hcAction === 'run') {
          setBtnBusy(hc, true);
          try {
            const res = await api(`/health/checks/${check.id}/run`, { method: 'POST' });
            if (!res.enabled) toast(`${res.service_name}: check is disabled`, 'info');
            else if (res.last_status === 'healthy') toast(`${res.service_name}: healthy — ${res.last_detail}${res.last_latency_ms != null ? ' in ' + fmtNum(res.last_latency_ms, 1) + ' ms' : ''}`, 'success');
            else if (res.last_status === 'paused') toast(`${res.service_name}: ${res.last_detail}`, 'info');
            else toast(`${res.service_name}: ${res.last_detail || res.last_status}`, 'error', 5200);
            await viewHealth(true);
          } catch (err) { toast(err.message, 'error'); setBtnBusy(hc, false); }
        }
        return;
      }
      const ab = e.target.closest('[data-alert-action]');
      if (!ab) return;
      const action = ab.dataset.alertAction;
      if (action === 'new') { openAlertChannelModal(); return; }
      const ch = (state.alertChannels || []).find((x) => x.id === ab.dataset.id);
      if (!ch) return;
      if (action === 'edit') { openAlertChannelModal(ch); return; }
      if (action === 'delete') {
        const ok = await confirmDialog({ title: `Delete alert channel "${ch.name}"?`, message: 'Future notifications stop immediately. The delivery history is kept.', confirmLabel: 'Delete channel', danger: true });
        if (!ok) return;
        try { await api(`/alerts/channels/${ch.id}`, { method: 'DELETE' }); toast(`Channel "${ch.name}" deleted`, 'success'); await viewHealth(true); } catch (err) { toast(err.message, 'error'); }
        return;
      }
      if (action === 'test') {
        setBtnBusy(ab, true);
        try {
          const res = await api(`/alerts/channels/${ch.id}/test`, { method: 'POST' });
          if (res.ok) toast(`Test alert delivered to "${ch.name}" (${res.detail})`, 'success');
          else toast(`Test alert failed for "${ch.name}": ${res.detail}`, 'error', 6000);
          await viewHealth(true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(ab, false); }
      }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  function openHealthCheckModal(check) {
    let kind = check.kind || 'http';
    const body = `<form id="hc-form" autocomplete="off" novalidate>
      <div class="form-error" id="hc-error">${icon('triangle-alert')}<span></span></div>
      <div class="form-inline-note">${icon('info')}<div>Service <b>${esc(check.service_name)}</b> → ${esc(check.instance_name)} on ${OS_META[check.target_node].label} :${check.host_port} · subsystem ${esc(check.subsystem_name)}. Probes run from the Linux node.</div></div>
      <div class="form-grid">
        <div class="field"><label for="hc-kind">Probe type</label><select class="input" id="hc-kind"><option value="http" ${kind === 'http' ? 'selected' : ''}>HTTP request</option><option value="tcp" ${kind === 'tcp' ? 'selected' : ''}>TCP connect</option></select></div>
        <div class="field" id="hc-path-wrap"><label for="hc-path">HTTP path</label><input class="input input-mono" id="hc-path" value="${esc(check.path || '/')}" maxlength="300" spellcheck="false" /></div>
        <div class="field" id="hc-expected-wrap"><label for="hc-expected">Expected status <span class="opt">2xx, 200, 2xx,3xx</span></label><input class="input input-mono" id="hc-expected" value="${esc(check.expected_status || '2xx')}" spellcheck="false" /></div>
        <div class="field"><label for="hc-interval">Interval (seconds) <span class="opt">5–3600</span></label><input class="input input-mono" id="hc-interval" type="number" min="5" max="3600" value="${check.interval_s}" /></div>
        <div class="field"><label for="hc-timeout">Timeout (seconds) <span class="opt">1–30</span></label><input class="input input-mono" id="hc-timeout" type="number" min="1" max="30" value="${check.timeout_s}" /></div>
        <div class="field"><label for="hc-threshold">Failure threshold <span class="opt">1–20 probes</span></label><input class="input input-mono" id="hc-threshold" type="number" min="1" max="20" value="${check.failure_threshold}" /></div>
        <div class="field" id="hc-cooldown-wrap"><label for="hc-cooldown">Restart cooldown (seconds) <span class="opt">10–7200</span></label><input class="input input-mono" id="hc-cooldown" type="number" min="10" max="7200" value="${check.restart_cooldown_s}" /></div>
      </div>
      <label class="check-row" id="hc-auto-row"><input type="checkbox" id="hc-auto" ${check.auto_restart ? 'checked' : ''} /><span><span class="cr-main">Self-healing auto-restart</span><span class="cr-sub">When consecutive failures reach the threshold, Stratos restarts the instance (no faster than the cooldown). Alerts and incidents are recorded either way.</span></span></label>
      <label class="check-row"><input type="checkbox" id="hc-enabled" ${check.enabled ? 'checked' : ''} /><span><span class="cr-main">Monitoring enabled</span><span class="cr-sub">Disabled checks never probe; stopped instances are paused automatically and resumes when started.</span></span></label>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="hc-submit">${icon('save')}Save check</button></div>
    </form>`;
    openModal({
      title: `Health check · ${esc(check.service_name)}`, subtitle: 'Tune probe behaviour, thresholds and self-healing.', body,
      onMount(el) {
        const form = el.querySelector('#hc-form'); const errBox = el.querySelector('#hc-error'); const submit = el.querySelector('#hc-submit');
        const kindSel = el.querySelector('#hc-kind'); const pathWrap = el.querySelector('#hc-path-wrap'); const expWrap = el.querySelector('#hc-expected-wrap');
        const syncKind = () => { kind = kindSel.value; pathWrap.classList.toggle('hidden', kind !== 'http'); expWrap.classList.toggle('hidden', kind !== 'http'); };
        kindSel.addEventListener('change', syncKind); syncKind();
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const payload = {
            kind, path: el.querySelector('#hc-path').value.trim() || '/', expected_status: el.querySelector('#hc-expected').value.trim().toLowerCase(),
            interval_s: Number(el.querySelector('#hc-interval').value), timeout_s: Number(el.querySelector('#hc-timeout').value),
            failure_threshold: Number(el.querySelector('#hc-threshold').value), auto_restart: el.querySelector('#hc-auto').checked,
            restart_cooldown_s: Number(el.querySelector('#hc-cooldown').value), enabled: el.querySelector('#hc-enabled').checked,
          };
          if (!Number.isFinite(payload.interval_s) || payload.interval_s < 5 || payload.interval_s > 3600) { showFormError(errBox, 'Interval must be between 5 and 3600 seconds.'); return; }
          if (!Number.isFinite(payload.failure_threshold) || payload.failure_threshold < 1 || payload.failure_threshold > 20) { showFormError(errBox, 'Failure threshold must be between 1 and 20.'); return; }
          setBtnBusy(submit, true);
          try {
            await api(`/health/checks/${check.id}`, { method: 'PATCH', body: payload });
            closeModal(); toast(`Health check for "${check.service_name}" updated`, 'success'); await refreshCurrent();
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
      },
    });
  }

  function openAlertChannelModal(channel = null, preType = 'webhook') {
    const isEdit = !!channel;
    let type = isEdit ? channel.type : preType;
    const meta = ALERT_TYPE_META[type] || ALERT_TYPE_META.webhook;
    const cfg = channel ? (channel.config_masked || {}) : {};
    const eventsAll = state.alertEvents || ['all', 'service.down', 'service.recovered', 'auto.restart', 'job.failed', 'job.succeeded', 'deployment.succeeded', 'deployment.failed', 'deployment.rollback', 'backup.restore'];
    const selectedEvents = new Set(isEdit ? (channel.events || ['all']) : ['all']);
    const typeOpts = Object.keys(ALERT_TYPE_META).map((k) => `<option value="${k}" ${k === type ? 'selected' : ''}>${esc(ALERT_TYPE_META[k].label)}</option>`).join('');
    const evChecks = eventsAll.map((ev) => `<label class="ev-check ${selectedEvents.has(ev) ? 'active' : ''}"><input type="checkbox" data-alert-event="${esc(ev)}" ${selectedEvents.has(ev) ? 'checked' : ''}/><span>${esc(ALERT_EVENT_LABELS[ev] || ev)}</span></label>`).join('');

    const body = `<form id="alert-form" autocomplete="off" novalidate>
      <div class="form-error" id="alert-error">${icon('triangle-alert')}<span></span></div>
      <div class="form-grid">
        <div class="field"><label for="alert-name">Channel name</label><input class="input" id="alert-name" maxlength="50" placeholder="e.g. ops-webhook" value="${isEdit ? esc(channel.name) : ''}" /></div>
        <div class="field"><label for="alert-type">Type</label><select class="input" id="alert-type" ${isEdit ? 'disabled' : ''}>${typeOpts}</select></div>
      </div>
      <div id="alert-config"></div>
      <div class="hint" id="alert-type-hint" style="margin:-6px 0 14px"></div>
      <div class="form-section-label">Send me alerts for</div>
      <div class="ev-grid" id="alert-events">${evChecks}</div>
      <label class="check-row" style="margin-top:12px"><input type="checkbox" id="alert-enabled" ${!isEdit || channel.enabled ? 'checked' : ''} /><span><span class="cr-main">Channel enabled</span><span class="cr-sub">Disabled channels stay configured but receive no alerts.</span></span></label>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="alert-submit">${icon(isEdit ? 'save' : 'plus')}${isEdit ? 'Save channel' : 'Add channel'}</button></div>
    </form>`;

    openModal({
      title: isEdit ? `Edit channel · ${esc(channel.name)}` : 'Add alert channel',
      subtitle: 'Choose where notifications go and which events you care about. Credentials are encrypted at rest and never returned unmasked.',
      body,
      onMount(el) {
        const form = el.querySelector('#alert-form'); const errBox = el.querySelector('#alert-error'); const submit = el.querySelector('#alert-submit');
        const typeSel = el.querySelector('#alert-type'); const cfgEl = el.querySelector('#alert-config'); const hintEl = el.querySelector('#alert-type-hint');
        const nameEl = el.querySelector('#alert-name');
        const renderConfig = () => {
          type = typeSel.value; const m = ALERT_TYPE_META[type] || ALERT_TYPE_META.webhook;
          hintEl.textContent = m.hint;
          const keep = isEdit ? 'Leave blank to keep the saved value' : '';
          if (type === 'telegram') {
            cfgEl.innerHTML = `<div class="form-grid"><div class="field"><label for="alert-token">Bot token ${isEdit ? '<span class="opt">saved — blank keeps it</span>' : ''}</label><input class="input input-mono" id="alert-token" type="password" autocomplete="new-password" placeholder="${isEdit ? 'Leave blank to keep current token' : '123456:ABC-DEF…'}" spellcheck="false" /></div><div class="field"><label for="alert-chat">Chat ID</label><input class="input input-mono" id="alert-chat" placeholder="e.g. 123456789" value="${isEdit ? esc(cfg.chat_id || '') : ''}" spellcheck="false" /></div></div>`;
          } else {
            const ph = type === 'slack' ? 'https://hooks.slack.com/services/…' : type === 'discord' ? 'https://discord.com/api/webhooks/…' : type === 'ntfy' ? 'https://ntfy.sh/my-topic' : 'https://example.com/hooks/stratos';
            cfgEl.innerHTML = `<div class="field"><label for="alert-url">${type === 'ntfy' ? 'Topic URL' : 'Webhook URL'} ${isEdit ? '<span class="opt">saved — blank keeps it</span>' : ''}</label><input class="input input-mono" id="alert-url" placeholder="${isEdit ? keep : ph}" spellcheck="false" autocomplete="off" /></div>`;
          }
        };
        typeSel.addEventListener('change', renderConfig); renderConfig();
        el.querySelector('#alert-events').addEventListener('change', (e) => {
          const cb = e.target.closest('[data-alert-event]'); if (!cb) return;
          const ev = cb.dataset.alertEvent;
          if (ev === 'all' && cb.checked) selectedEvents.clear();
          else selectedEvents.delete('all');
          if (cb.checked) selectedEvents.add(ev); else selectedEvents.delete(ev);
          if (!selectedEvents.size) selectedEvents.add('all');
          el.querySelectorAll('[data-alert-event]').forEach((x) => {
            x.checked = selectedEvents.has(x.dataset.alertEvent);
            x.closest('.ev-check').classList.toggle('active', x.checked);
          });
        });
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const name = nameEl.value.trim();
          if (name.length < 2) { showFormError(errBox, 'Give the channel a name (2–50 characters).'); return; }
          const config = {};
          if (type === 'telegram') {
            const tok = el.querySelector('#alert-token').value.trim(); const chat = el.querySelector('#alert-chat').value.trim();
            if (tok) config.bot_token = tok; if (chat) config.chat_id = chat;
            if (!isEdit && (!config.bot_token || !config.chat_id)) { showFormError(errBox, 'Telegram needs both a bot token and a chat id.'); return; }
          } else {
            const url = el.querySelector('#alert-url').value.trim(); if (url) config.url = url;
            if (!isEdit && !config.url) { showFormError(errBox, 'Enter the webhook URL.'); return; }
          }
          const payload = { name, events: Array.from(selectedEvents), enabled: el.querySelector('#alert-enabled').checked };
          if (Object.keys(config).length) payload.config = config;
          setBtnBusy(submit, true);
          try {
            if (isEdit) await api(`/alerts/channels/${channel.id}`, { method: 'PATCH', body: payload });
            else await api('/alerts/channels', { method: 'POST', body: { ...payload, type, config } });
            closeModal(); toast(isEdit ? `Channel "${name}" updated` : `Alert channel "${name}" added`, 'success');
            state.healthTab = 'alerts'; await refreshCurrent();
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
        setTimeout(() => nameEl.focus(), 40);
      },
    });
  }

  async function viewHealth(soft = false) {
    if (state.route !== 'health') return;
    if (!soft) setLoading();
    try {
      const [a, b, c, d] = await Promise.all([
        api('/health/checks'), api('/health/incidents?limit=60'), api('/alerts/channels'), api('/alerts/deliveries?limit=60'),
      ]);
      if (state.route !== 'health') return;
      state.healthChecks = a.checks || [];
      state.healthIncidents = b.incidents || [];
      state.alertChannels = c.channels || [];
      state.alertEvents = c.events || ['all'];
      state.alertDeliveries = d.deliveries || [];
      drawHealth();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  // ---------------------------------------------------------------------------
  // Scheduler & backups
  // ---------------------------------------------------------------------------

  function cronHuman(expr) {
    const p = String(expr || '').trim().split(/\s+/);
    if (p.length !== 5) return 'Custom schedule';
    const [mi, h, dom, mon, dow] = p;
    const isNum = (x) => /^\d+$/.test(x);
    const pad = (x) => String(x).padStart(2, '0');
    if (p.join(' ') === '* * * * *') return 'Every minute';
    if (mi.startsWith('*/') && isNum(mi.slice(2)) && h === '*' && dom === '*' && mon === '*' && dow === '*') return `Every ${mi.slice(2)} minutes`;
    if (isNum(mi) && h === '*' && dom === '*' && mon === '*' && dow === '*') return `Hourly at :${pad(mi)}`;
    if (isNum(mi) && isNum(h) && dom === '*' && mon === '*' && dow === '*') return `Daily at ${pad(h)}:${pad(mi)}`;
    if (isNum(mi) && isNum(h) && dom === '*' && mon === '*' && /^[0-6]$/.test(dow)) return `Weekly · ${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][Number(dow)]} ${pad(h)}:${pad(mi)}`;
    if (isNum(mi) && isNum(h) && isNum(dom) && mon === '*' && dow === '*') return `Monthly on day ${dom} at ${pad(h)}:${pad(mi)}`;
    return 'Custom cron';
  }

  function fmtFileSizeShort(n) {
    const v = Number(n) || 0;
    if (v < 1024) return `${v} B`;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(v < 10240 ? 1 : 0)} KB`;
    return `${(v / (1024 * 1024)).toFixed(1)} MB`;
  }

  function drawScheduler() {
    const v = view();
    const jobs = state.jobs || [];
    const runs = state.jobRuns || [];
    const backups = state.backups || [];
    const jobRows = jobs.map((j) => `<tr>
      <td><div class="cell-entity"><span class="file-ico code">${icon(j.icon || 'clock')}</span><div class="cell-stack"><div class="cell-main">${esc(j.name)}</div><div class="cell-sub">${esc(j.type_label)}</div></div></div></td>
      <td><div class="cell-main" style="font-size:12.4px">${esc(cronHuman(j.schedule))}</div><div class="cell-sub mono">${esc(j.schedule)}</div></td>
      <td>${j.enabled ? `<span class="badge green"><span class="dot green pulse"></span>Enabled</span><div class="cell-sub">${j.next_run_at ? `next ${esc(fmtDate(j.next_run_at))}` : 'next run pending'}</div>` : '<span class="badge gray">Disabled</span><div class="cell-sub">not scheduled</div>'}</td>
      <td>${j.last_run_at ? `<span class="badge ${j.last_status === 'ok' ? 'green' : 'red'}"><span class="dot ${j.last_status === 'ok' ? 'green' : 'red'}"></span>${j.last_status === 'ok' ? 'OK' : 'Failed'}</span><div class="cell-sub" title="${esc(j.last_output || '')}">${esc(timeAgo(j.last_run_at))}</div>` : '<span class="dim" style="font-size:12.2px">Never run</span>'}</td>
      <td class="actions"><div class="cell-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-job-action="run" data-id="${esc(j.id)}" title="Run now">${icon('play')}Run now</button>
        <button type="button" class="btn btn-ghost btn-icon btn-sm" data-job-action="toggle" data-id="${esc(j.id)}" title="${j.enabled ? 'Disable schedule' : 'Enable schedule'}" aria-label="Toggle schedule">${icon('power')}</button>
        <button type="button" class="btn btn-ghost btn-icon btn-sm" data-job-action="edit" data-id="${esc(j.id)}" title="Edit job" aria-label="Edit job">${icon('pencil')}</button>
        <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-job-action="delete" data-id="${esc(j.id)}" title="Delete job" aria-label="Delete job">${icon('trash-2')}</button>
      </div></td>
    </tr>`).join('');

    const runItems = runs.slice(0, 12).map((r) => `<div class="run-item">
      <span class="dot ${r.status === 'ok' ? 'green' : 'red'}" style="margin-top:5px"></span>
      <div class="run-main">
        <div class="run-top"><span class="cell-main" style="font-size:12.5px">${esc(r.job_name || 'job')}</span><span class="badge gray" style="height:19px;font-size:10.5px">${esc(r.trigger)}</span><span class="badge ${r.status === 'ok' ? 'green' : 'red'}" style="height:19px;font-size:10.5px">${r.status === 'ok' ? 'OK' : 'Failed'}</span></div>
        <div class="run-sub"><span title="${esc(fmtFullDate(r.started_at))}">${esc(timeAgo(r.started_at))}</span>${r.duration_ms != null ? ` · ${(r.duration_ms / 1000).toFixed(1)} s` : ''}<span class="run-out" title="${esc(r.output || '')}"> — ${esc(truncate(String(r.output || '(no output)').split('\n')[0], 100))}</span></div>
      </div>
      <button type="button" class="btn btn-ghost btn-icon btn-sm" data-run-view="${esc(r.id)}" title="View output" aria-label="View run output">${icon('file-text')}</button>
    </div>`).join('');

    const backupItems = backups.map((b) => `<div class="backup-item">
      <span class="file-ico">${icon(b.node === 'windows' ? 'app-window' : 'hard-drive')}</span>
      <div class="backup-main">
        <div class="run-top"><span class="cell-main" style="font-size:12.6px">${esc(b.volume_name || 'volume')}</span>${osChip(b.node, 'sm')}<span class="badge gray" style="height:19px;font-size:10.5px">${esc(fmtFileSizeShort(b.size_bytes))}</span></div>
        <div class="backup-sub mono" title="${esc(b.path)}">${esc(truncate(b.filename || b.path, 42))}</div>
        <div class="run-sub">${esc(timeAgo(b.created_at))}${b.note ? ` · ${esc(b.note)}` : ''}${b.exists === false ? ' · <span style="color:#fda4af">archive missing</span>' : ''}</div>
      </div>
      <div class="cell-actions">
        ${b.downloadable && b.exists !== false ? `<a class="btn btn-ghost btn-icon btn-sm" href="/api/backups/${esc(b.id)}/download" title="Download archive" aria-label="Download archive">${icon('download')}</a>` : ''}
        <button type="button" class="btn btn-ghost btn-icon btn-sm" data-backup-action="restore" data-id="${esc(b.id)}" title="Restore backup" aria-label="Restore backup">${icon('rotate-cw')}</button>
        <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-backup-action="delete" data-id="${esc(b.id)}" title="Delete backup" aria-label="Delete backup">${icon('trash-2')}</button>
      </div>
    </div>`).join('');

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Scheduler &amp; backups</h1><p class="page-sub">Cron-style jobs for backups, restarts, Docker hygiene, history cleanup and commands on either host — with run history and restore points.</p></div>
        <div class="page-actions"><button type="button" class="btn btn-primary" data-sched-action="new-job">${icon('plus')}New job</button></div>
      </div>
      <div class="notice info">${icon('clock')}<div class="grow"><b>Cron uses the server’s local timezone.</b> Schedules are 5-field cron expressions (<span class="mono">minute hour day month weekday</span>). The scheduler checks every few seconds, never overlaps runs of the same job, and records every run’s output.</div></div>
      <section class="card" style="margin-bottom:14px">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Scheduled jobs</div><div class="card-sub">${jobs.length} job${jobs.length === 1 ? '' : 's'} · ${jobs.filter((j) => j.enabled).length} enabled</div></div></div>
        ${jobs.length ? `<div class="table-wrap"><table class="data"><thead><tr><th>Job</th><th>Schedule</th><th>State</th><th>Last run</th><th class="actions">Actions</th></tr></thead><tbody>${jobRows}</tbody></table></div>` : `<div class="empty"><div class="empty-ico">${icon('clock')}</div><h3>No scheduled jobs</h3><p>Automate backups of volumes, scheduled restarts, Docker image pruning, history cleanup or arbitrary commands on Linux and Windows.</p><button type="button" class="btn btn-primary" data-sched-action="new-job">${icon('plus')}Create your first job</button></div>`}
      </section>
      <div class="grid-half">
        <section class="card">
          <div class="card-head"><div><div class="card-title">Recent runs</div><div class="card-sub">Manual and scheduled executions</div></div><span class="badge gray">${runs.length}</span></div>
          <div class="card-body" style="padding-top:10px">${runItems || `<div class="empty sm" style="padding:26px 8px"><div class="empty-ico">${icon('play')}</div><h3>No runs yet</h3><p>Use <b>Run now</b> on a job to execute it immediately.</p></div>`}</div>
        </section>
        <section class="card">
          <div class="card-head"><div><div class="card-title">Backups</div><div class="card-sub">Linux archives live in <span class="mono">data/backups</span> · Windows zips in <span class="mono">C:\\ProgramData\\Stratos\\backups</span></div></div><span class="badge gray">${backups.length}</span></div>
          <div class="card-body" style="padding-top:10px">${backupItems || `<div class="empty sm" style="padding:26px 8px"><div class="empty-ico">${icon('hard-drive')}</div><h3>No backups yet</h3><p>Create a backup-volume job, or press the backup button on any volume in Storage.</p><a class="btn btn-secondary btn-sm" href="#/storage">${icon('hard-drive')}Open Storage</a></div>`}</div>
        </section>
      </div>`;

    v.onclick = async (e) => {
      if (e.target.closest('[data-sched-action="new-job"]')) { openJobModal(); return; }
      const jb = e.target.closest('[data-job-action]');
      if (jb) {
        const job = (state.jobs || []).find((j) => j.id === jb.dataset.id);
        if (!job) return;
        const action = jb.dataset.jobAction;
        if (action === 'edit') { openJobModal(job); return; }
        if (action === 'delete') {
          const ok = await confirmDialog({ title: `Delete scheduled job "${job.name}"?`, message: 'The schedule is removed. Existing run records and backups stay available.', confirmLabel: 'Delete job', danger: true });
          if (!ok) return;
          try { await api(`/jobs/${job.id}`, { method: 'DELETE' }); toast(`Job "${job.name}" deleted`, 'success'); await viewScheduler(true); } catch (err) { toast(err.message, 'error'); }
          return;
        }
        if (action === 'toggle') {
          setBtnBusy(jb, true);
          try {
            const res = await api(`/jobs/${job.id}`, { method: 'PATCH', body: { enabled: !job.enabled } });
            toast(`Job "${job.name}" ${res.enabled ? 'enabled' : 'disabled'}`, 'success');
            await viewScheduler(true);
          } catch (err) { toast(err.message, 'error'); setBtnBusy(jb, false); }
          return;
        }
        if (action === 'run') {
          setBtnBusy(jb, true);
          toast(`Running "${job.name}"…`, 'info', 1800);
          try {
            const run = await api(`/jobs/${job.id}/run`, { method: 'POST' });
            if (run.status === 'ok') toast(`Job "${job.name}" finished OK`, 'success'); 
            else toast(`Job "${job.name}" failed — open the run output for details`, 'error', 6000);
            await viewScheduler(true);
            if (run.status !== 'ok') openRunOutputModal(run);
          } catch (err) { toast(err.message, 'error'); setBtnBusy(jb, false); }
        }
        return;
      }
      const rv = e.target.closest('[data-run-view]');
      if (rv) {
        const run = (state.jobRuns || []).find((r) => r.id === rv.dataset.runView);
        if (run) openRunOutputModal(run);
        return;
      }
      const ba = e.target.closest('[data-backup-action]');
      if (ba) {
        const bk = (state.backups || []).find((b) => b.id === ba.dataset.id);
        if (!bk) return;
        if (ba.dataset.backupAction === 'restore') { await restoreBackupFlow(bk); return; }
        if (ba.dataset.backupAction === 'delete') {
          const ok = await confirmDialog({ title: `Delete backup of "${bk.volume_name}"?`, message: `The archive <code style="font-family:var(--mono);font-size:11.5px">${esc(bk.filename || bk.path)}</code> is removed from disk and this list. The volume itself is not touched.`, confirmLabel: 'Delete backup', danger: true });
          if (!ok) return;
          try { await api(`/backups/${bk.id}`, { method: 'DELETE' }); toast('Backup deleted', 'success'); await viewScheduler(true); } catch (err) { toast(err.message, 'error'); }
        }
      }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  async function restoreBackupFlow(bk) {
    if (!bk) return;
    const ok = await confirmDialog({
      title: `Restore backup of "${bk.volume_name}"?`,
      message: `All current contents of the ${OS_META[bk.node].label} volume <b>${esc(bk.volume_name)}</b> are replaced with archive <code style="font-family:var(--mono);font-size:11.5px">${esc(bk.filename || bk.path)}</code>.`,
      detail: 'Attached instances must be stopped first — Stratos refuses to overwrite a volume that is in use by a running instance. Files written after the backup are lost.',
      confirmLabel: 'Restore backup', danger: true,
    });
    if (!ok) return;
    try {
      const res = await api(`/backups/${bk.id}/restore`, { method: 'POST' });
      toast(`Backup restored into volume "${res.volume_name}"`, 'success');
      await viewScheduler(true);
    } catch (err) { toast(err.message, 'error', 6000); }
  }

  function openRunOutputModal(run) {
    openModal({
      title: `${icon('file-text')} Run output · ${esc(run.job_name || 'job')}`,
      subtitle: `${esc(run.trigger)} trigger · ${esc(fmtFullDate(run.started_at))} · ${run.duration_ms != null ? (run.duration_ms / 1000).toFixed(1) + ' s' : '—'} · <span class="badge ${run.status === 'ok' ? 'green' : 'red'}" style="vertical-align:middle">${run.status === 'ok' ? 'OK' : 'Failed'}</span>`,
      size: 'wide',
      body: `<pre class="log-pre" style="max-height:52vh">${esc(run.output || '(no output)')}</pre>`,
      footer: `<button type="button" class="btn btn-secondary" data-copy-target="#run-out-pre" style="display:none"></button><button type="button" class="btn btn-primary" data-close>Close</button>`,
    });
  }

  async function viewScheduler(soft = false) {
    if (state.route !== 'scheduler') return;
    if (!soft) setLoading();
    try {
      const [a, b, c] = await Promise.all([api('/jobs'), api('/job-runs?limit=50'), api('/backups?limit=50')]);
      if (state.route !== 'scheduler') return;
      state.jobs = a.jobs || [];
      state.jobTypes = a.types || [];
      state.jobRuns = b.runs || [];
      state.backups = c.backups || [];
      drawScheduler();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  async function openJobModal(job = null) {
    const isEdit = !!job;
    let vols, insts, secrets;
    try {
      const [a, b, c] = await Promise.all([api('/volumes'), api('/instances'), api('/secrets')]);
      vols = a.volumes || []; insts = b.instances || []; secrets = c.secrets || [];
    } catch (err) { toast(err.message, 'error'); return; }
    const types = state.jobTypes || [];
    const editCfg = job ? (job.config || {}) : {};
    let jtype = isEdit ? job.job_type : (editCfg.job_type || (types.find((t) => t.key === 'backup_volume') ? 'backup_volume' : types[0] && types[0].key) || 'backup_volume');
    const typeOpts = types.map((t) => `<option value="${esc(t.key)}" ${t.key === jtype ? 'selected' : ''}>${esc(t.label)}</option>`).join('');
    const body = `<form id="job-form" autocomplete="off" novalidate>
      <div class="form-error" id="job-error">${icon('triangle-alert')}<span></span></div>
      <div class="form-grid">
        <div class="field"><label for="job-name">Job name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="job-name" maxlength="40" placeholder="nightly-backup" value="${isEdit ? esc(job.name) : ''}" spellcheck="false" ${isEdit ? '' : 'autofocus'} /></div>
        <div class="field"><label for="job-type">Action</label><select class="input" id="job-type" ${isEdit ? 'disabled' : ''}>${typeOpts}</select></div>
      </div>
      <div class="hint" id="job-type-desc" style="margin:-8px 0 14px"></div>
      <div id="job-config"></div>
      <div class="field"><label for="job-schedule">Schedule <span class="opt">cron · server local time</span></label><input class="input input-mono" id="job-schedule" placeholder="0 3 * * *" value="${isEdit ? esc(job.schedule) : '0 3 * * *'}" spellcheck="false" />
        <div class="cron-presets">${[['*/5 * * * *', 'Every 5 min'], ['*/15 * * * *', 'Every 15 min'], ['0 * * * *', 'Hourly'], ['0 3 * * *', 'Daily 03:00'], ['0 4 * * 0', 'Sun 04:00']].map(([c, l]) => `<button type="button" class="cron-preset" data-cron="${c}">${l}</button>`).join('')}</div>
        <div class="hint" id="job-cron-hint">5 fields: minute hour day-of-month month day-of-week. Runs fire at most once per minute while the scheduler worker is running.</div></div>
      <label class="check-row"><input type="checkbox" id="job-enabled" ${!isEdit || job.enabled ? 'checked' : ''} /><span><span class="cr-main">Schedule enabled</span><span class="cr-sub">Disabled jobs can still be run manually with Run now.</span></span></label>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="job-submit">${icon(isEdit ? 'save' : 'plus')}${isEdit ? 'Save job' : 'Create job'}</button></div>
    </form>`;

    openModal({
      title: isEdit ? `Edit job · ${esc(job.name)}` : 'New scheduled job', subtitle: 'Automate routine operations on your local cloud.', size: '', body,
      onMount(el) {
        const form = el.querySelector('#job-form'); const errBox = el.querySelector('#job-error'); const submit = el.querySelector('#job-submit');
        const typeSel = el.querySelector('#job-type'); const cfgEl = el.querySelector('#job-config'); const descEl = el.querySelector('#job-type-desc');
        const scheduleEl = el.querySelector('#job-schedule');
        const renderConfig = () => {
          jtype = typeSel.value;
          const meta = types.find((t) => t.key === jtype) || { desc: '' };
          descEl.textContent = meta.desc || '';
          if (jtype === 'backup_volume') {
            const opts = vols.map((v) => `<option value="${esc(v.id)}" ${editCfg.volume_id === v.id ? 'selected' : ''}>${esc(v.subsystem_name)} / ${esc(v.name)} · ${v.node} · ${esc(v.id)}${v.attached_to ? ' · attached' : ''}</option>`).join('');
            cfgEl.innerHTML = `<div class="field"><label for="cfg-volume">Volume to archive</label><select class="input input-mono" id="cfg-volume">${opts || '<option value="">No volumes exist — create one in Storage first</option>'}</select></div>`;
          } else if (jtype === 'restart_instance') {
            const opts = insts.map((i) => `<option value="${esc(i.id)}" ${editCfg.instance_id === i.id ? 'selected' : ''}>${esc(i.subsystem_name)} / ${esc(i.name)} · ${OS_META[i.node].label} · ${esc(i.status)}</option>`).join('');
            cfgEl.innerHTML = `<div class="field"><label for="cfg-instance">Instance to restart</label><select class="input input-mono" id="cfg-instance">${opts || '<option value="">No instances exist — launch one first</option>'}</select></div>`;
          } else if (jtype === 'run_command') {
            const node = editCfg.node || 'linux';
            cfgEl.innerHTML = `<div class="form-grid">
                <div class="field"><label for="cfg-node">Host</label><select class="input" id="cfg-node"><option value="linux" ${node === 'linux' ? 'selected' : ''}>Linux node · bash</option><option value="windows" ${node === 'windows' ? 'selected' : ''}>Windows node · PowerShell</option></select></div>
                <div class="field"><label for="cfg-cwd">Working directory <span class="opt">optional</span></label><input class="input input-mono" id="cfg-cwd" placeholder="${node === 'linux' ? '/path/to/working/dir' : 'C:\\Users\\<user>'}" value="${esc(editCfg.cwd || '')}" spellcheck="false" /></div>
              </div>
              <div class="field"><label for="cfg-command">Command</label><textarea class="input input-mono" id="cfg-command" rows="3" spellcheck="false" placeholder="${node === 'linux' ? "echo 'hello from cron'" : "Write-Output 'hello from Windows'"}">${esc(editCfg.command || '')}</textarea></div>
              <label class="check-row ${node === 'windows' ? 'hidden' : ''}" id="cfg-root-row"><input type="checkbox" id="cfg-root" ${editCfg.root ? 'checked' : ''} /><span><span class="cr-main">Run as root on Linux</span><span class="cr-sub">Uses the privileged helper. Without this, commands run as your normal OS user.</span></span></label>`;
            const nodeSel = cfgEl.querySelector('#cfg-node'); const rootRow = cfgEl.querySelector('#cfg-root-row'); const cwdEl = cfgEl.querySelector('#cfg-cwd'); const cmdEl = cfgEl.querySelector('#cfg-command');
            nodeSel.addEventListener('change', () => {
              const n = nodeSel.value; rootRow.classList.toggle('hidden', n === 'windows');
              cmdEl.placeholder = n === 'linux' ? "echo 'hello from cron'" : "Write-Output 'hello from Windows'";
              cwdEl.placeholder = n === 'linux' ? '/path/to/working/dir' : 'C:\\Users\\<user>';
            });
          } else if (jtype === 'offsite_backup') {
            const tool = editCfg.tool || 'restic';
            const envSel = editCfg.env_secret_ids || [];
            const pwdOpts = `<option value="">Select a secret…</option>` + secrets.map((x) => `<option value="${esc(x.id)}" ${editCfg.password_secret_id === x.id ? 'selected' : ''}>${esc(x.name)} · ${esc(x.subsystem_name)}</option>`).join('');
            const envList = secrets.length ? secrets.map((x) => `<label class="secret-chip ${envSel.includes(x.id) ? 'active' : ''}"><input type="checkbox" data-offsite-env-value="${esc(x.id)}" data-offsite-env ${envSel.includes(x.id) ? 'checked' : ''}/><span class="mono">${esc(x.name)}</span><span class="sc-desc">${esc(x.subsystem_name || '')}</span></label>`).join('') : '<span class="dim" style="font-size:12px">No secrets in the vault yet. Create them under Secrets (names become environment variables, e.g. AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, RCLONE_CONFIG_S3_TYPE, …).</span>';
            cfgEl.innerHTML = `<div class="form-grid">
                <div class="field"><label for="cfg-offsite-tool">Offsite tool</label><select class="input" id="cfg-offsite-tool"><option value="restic" ${tool === 'restic' ? 'selected' : ''}>restic — encrypted, deduplicated snapshots</option><option value="rclone" ${tool === 'rclone' ? 'selected' : ''}>rclone — sync/copy to any remote</option></select></div>
                <div class="field"><label for="cfg-offsite-target">Repository / destination</label><input class="input input-mono" id="cfg-offsite-target" value="${esc(editCfg.target || '')}" spellcheck="false" /></div>
              </div>
              <div class="field" id="cfg-offsite-pwd-row"><label for="cfg-offsite-pwd">restic password secret</label><select class="input input-mono" id="cfg-offsite-pwd">${pwdOpts}</select><div class="hint">The secret’s value is passed as <code class="mono">RESTIC_PASSWORD</code> (never stored in the job). Create a secret named e.g. <code class="mono">BACKUP_PASSWORD</code> in Secrets.</div></div>
              <div class="field"><label>Extra environment secrets <span class="opt">optional · injected as env vars when the job runs</span></label><div class="secret-pick-list" id="cfg-offsite-env-list">${envList}</div></div>
              <div class="form-grid">
                <div class="field"><label for="cfg-offsite-paths">Paths to back up <span class="opt">one absolute path per line · blank = data/backups</span></label><textarea class="input input-mono" id="cfg-offsite-paths" rows="2" spellcheck="false" placeholder="(default) ${esc('data/backups')}">${esc((editCfg.paths || []).join('\n'))}</textarea></div>
                <div class="field"><label for="cfg-offsite-keep">restic keep_last <span class="opt">0 = never forget</span></label><input class="input input-mono" id="cfg-offsite-keep" type="number" min="0" max="365" value="${editCfg.keep_last != null ? editCfg.keep_last : 14}" /></div>
              </div>
              <div class="hint" id="cfg-offsite-hint"></div>`;
            const oTool = cfgEl.querySelector('#cfg-offsite-tool');
            const syncO = () => {
              const isR = oTool.value === 'restic';
              cfgEl.querySelector('#cfg-offsite-pwd-row').style.display = isR ? '' : 'none';
              const tgt = cfgEl.querySelector('#cfg-offsite-target');
              tgt.placeholder = isR ? 's3:https://s3.us-east-1.amazonaws.com/bucket/stratos or /mnt/backup/restic' : 's3:bucket/stratos-backups or /mnt/backup/rclone';
              cfgEl.querySelector('#cfg-offsite-hint').textContent = isR
                ? 'restic stores encrypted, deduplicated snapshots. For S3/B2/R2 add credential secrets (AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, …) above. The repository is initialised automatically on first run.'
                : 'rclone copies each path non-destructively to <destination>/<path basename>. Configure remotes through RCLONE_CONFIG_<REMOTE>_* env secrets (for example RCLONE_CONFIG_S3_TYPE=s3, RCLONE_CONFIG_S3_PROVIDER=AWS, RCLONE_CONFIG_S3_ACCESS_KEY_ID=…, RCLONE_CONFIG_S3_SECRET_ACCESS_KEY=…, RCLONE_CONFIG_S3_ENDPOINT=…) or use a local path.';
            };
            oTool.addEventListener('change', syncO); syncO();
            cfgEl.querySelector('#cfg-offsite-env-list').addEventListener('change', (ev) => {
              const cb = ev.target.closest('[data-offsite-env]'); if (cb) cb.closest('.secret-chip').classList.toggle('active', cb.checked);
            });
          } else if (jtype === 'cleanup_events') {
            cfgEl.innerHTML = `<div class="form-grid"><div class="field"><label for="cfg-keep-events">Keep latest events</label><input class="input input-mono" id="cfg-keep-events" type="number" min="100" max="100000" value="${editCfg.keep_events || 4000}" /></div><div class="field"><label for="cfg-keep-runs">Keep latest job runs</label><input class="input input-mono" id="cfg-keep-runs" type="number" min="50" max="50000" value="${editCfg.keep_runs || 500}" /></div></div>`;
          } else {
            cfgEl.innerHTML = `<div class="form-inline-note">${icon('info')}<div>${esc(meta.desc || '')} No extra configuration is needed for this action.</div></div>`;
          }
        };
        typeSel.addEventListener('change', renderConfig); renderConfig();
        el.querySelectorAll('.cron-preset').forEach((b) => b.addEventListener('click', () => { scheduleEl.value = b.dataset.cron; }));
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const name = el.querySelector('#job-name').value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$/.test(name)) { showFormError(errBox, 'Job name must be 2–40 lowercase letters, numbers or hyphens.'); return; }
          const schedule = scheduleEl.value.trim(); if (!schedule) { showFormError(errBox, 'Enter a 5-field cron schedule.'); return; }
          const config = {};
          if (jtype === 'backup_volume') { const v = (el.querySelector('#cfg-volume') || {}).value; if (!v) { showFormError(errBox, 'Select a volume to back up (create one in Storage if the list is empty).'); return; } config.volume_id = v; }
          else if (jtype === 'restart_instance') { const i = (el.querySelector('#cfg-instance') || {}).value; if (!i) { showFormError(errBox, 'Select an instance to restart.'); return; } config.instance_id = i; }
          else if (jtype === 'run_command') {
            config.node = el.querySelector('#cfg-node').value;
            config.command = el.querySelector('#cfg-command').value.trim();
            config.cwd = el.querySelector('#cfg-cwd').value.trim();
            if (config.node === 'linux') config.root = el.querySelector('#cfg-root').checked;
            if (!config.command) { showFormError(errBox, 'Enter the command to run.'); return; }
          } else if (jtype === 'offsite_backup') {
            config.tool = el.querySelector('#cfg-offsite-tool').value;
            config.target = el.querySelector('#cfg-offsite-target').value.trim();
            if (!config.target) { showFormError(errBox, 'Enter the restic repository or rclone destination.'); return; }
            if (config.tool === 'restic') {
              const pwd = el.querySelector('#cfg-offsite-pwd').value;
              if (!pwd) { showFormError(errBox, 'Select a restic password secret (create one under Secrets first).'); return; }
              config.password_secret_id = pwd;
            }
            config.env_secret_ids = Array.from(el.querySelectorAll('[data-offsite-env]:checked')).map((x) => x.dataset.offsiteEnvValue);
            config.paths = el.querySelector('#cfg-offsite-paths').value.split('\n').map((x) => x.trim()).filter(Boolean);
            config.keep_last = Number(el.querySelector('#cfg-offsite-keep').value || 0);
          } else if (jtype === 'cleanup_events') {
            config.keep_events = Number(el.querySelector('#cfg-keep-events').value); config.keep_runs = Number(el.querySelector('#cfg-keep-runs').value);
          }
          const payload = { name, schedule, enabled: el.querySelector('#job-enabled').checked, config };
          setBtnBusy(submit, true);
          try {
            if (isEdit) await api(`/jobs/${job.id}`, { method: 'PATCH', body: payload });
            else await api('/jobs', { method: 'POST', body: { ...payload, job_type: jtype } });
            closeModal(); toast(isEdit ? `Job "${name}" updated` : `Job "${name}" created`, 'success'); await viewScheduler(true);
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
        setTimeout(() => { const n = el.querySelector('#job-name'); if (n && !isEdit) n.focus(); }, 40);
      },
    });
  }

  // ---------------------------------------------------------------------------
  // Builds (Git -> Dockerfile -> optional automatic blueprint deploy)
  // ---------------------------------------------------------------------------

  function buildStatusBadge(b) {
    const map = { idle: ['gray', 'Idle', ''], queued: ['blue', 'Queued', 'pulse'], building: ['blue', 'Building', 'pulse'], succeeded: ['green', 'Succeeded', ''], failed: ['red', 'Failed', ''] };
    const [cls, label, pulse] = map[b.status] || ['gray', b.status || 'Unknown', ''];
    return `<span class="badge ${cls}"><span class="dot ${cls === 'gray' ? '' : cls} ${pulse}"></span>${label}</span>`;
  }

  function drawBuilds() {
    const v = view();
    const builds = state.builds || [];
    const bps = state.blueprints || [];
    const cards = builds.map((b) => {
      const bp = bps.find((x) => x.id === b.deploy_blueprint_id);
      const safeUrl = /^https?:\/\//.test(b.repo_url) ? b.repo_url : '';
      const repoHtml = safeUrl ? `<a class="link mono" style="font-size:11.6px" href="${esc(safeUrl)}" target="_blank" rel="noopener">${esc(truncate(b.repo_url.replace(/^https?:\/\//, ''), 50))}</a>` : `<code class="mono" style="font-size:11.6px;color:var(--text-2)" title="${esc(b.repo_url)}">${esc(truncate(b.repo_url, 52))}</code>`;
      return `<article class="card build-card">
        <div class="bp-head">
          <div class="bp-ico ${b.status === 'failed' ? 'off' : b.status === 'succeeded' ? 'builtin' : 'custom'}">${icon('workflow')}</div>
          <div style="min-width:0;flex:1">
            <div class="bp-title">${esc(b.name)}</div>
            <div class="bp-badges">${buildStatusBadge(b)}<span class="badge gray mono" style="font-size:10.5px">${esc(b.image_tag)}</span>${b.build_number ? `<span class="badge blue">v${b.build_number}</span>` : ''}</div>
          </div>
        </div>
        <div class="build-repo">${icon('git-branch')}${repoHtml}<span class="badge violet">${esc(b.ref || 'default')}</span></div>
        <div class="build-meta">
          <div><span class="dim">Dockerfile</span> <code class="mono">${esc(b.dockerfile)}</code> <span class="dim">· context</span> <code class="mono">${esc(b.context_dir)}</code></div>
          <div><span class="dim">Image</span> <code class="mono">${b.image_ref ? esc(b.image_ref) : esc(b.image_tag) + ':latest (not built)'}</code>${b.commit_sha ? ` <span class="dim">· commit</span> <code class="mono" title="${esc(b.commit_sha)}">${esc(b.commit_sha.slice(0, 7))}</code>` : ''}</div>
          <div><span class="dim">Last build</span> ${b.last_build_at ? `${esc(timeAgo(b.last_build_at))} <span class="dim">· ${esc(b.detail || '')}</span>` : '<span class="dim">never</span>'}</div>
          ${bp ? `<div><span class="dim">Deploy target</span> ${esc(bp.title)} <span class="dim">· versioned subsystems</span> <code class="mono">${esc(b.deploy_subsystem_prefix || bp.name)}-vN</code>${b.last_deploy_subsystem ? ` · last: <span class="badge ${b.last_deploy_error ? 'amber' : 'green'}">${esc(b.last_deploy_subsystem)}</span>` : ''}</div>` : '<div><span class="dim">Deploy target</span> none — image only</div>'}
        </div>
        ${b.last_deploy_error ? `<div class="notice warn" style="margin:0;padding:8px 10px;font-size:12px">${icon('triangle-alert')}<div class="grow"><b>Last deploy failed:</b> ${esc(truncate(b.last_deploy_error, 170))}</div></div>` : ''}
        <div class="bp-foot">
          <button type="button" class="btn btn-primary btn-sm" data-build-action="build" data-id="${esc(b.id)}" ${b.active ? 'disabled' : ''}>${icon(b.active ? 'loader-circle' : 'play', b.active ? 'spin' : '')}${b.active ? 'Building…' : 'Build now'}</button>
          <button type="button" class="btn btn-ghost btn-sm" data-build-action="logs" data-id="${esc(b.id)}">${icon('file-text')}Logs</button>
          <button type="button" class="btn btn-ghost btn-sm" data-build-action="edit" data-id="${esc(b.id)}">${icon('pencil')}Edit</button>
          <button type="button" class="btn btn-ghost btn-icon btn-sm" data-build-action="rotate" data-id="${esc(b.id)}" title="Rotate webhook secret" aria-label="Rotate webhook secret">${icon('key-round')}</button>
          <button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-build-action="delete" data-id="${esc(b.id)}" title="Delete build" aria-label="Delete build">${icon('trash-2')}</button>
        </div>
      </article>`;
    }).join('');

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Builds</h1><p class="page-sub">Build Docker images from Git repositories with their Dockerfile, trigger them from GitHub webhooks or any CI, and optionally roll out a new versioned subsystem from a linked blueprint.</p></div>
        <div class="page-actions"><button type="button" class="btn btn-primary" data-build-action="new">${icon('plus')}New build</button></div>
      </div>
      <div class="notice info">${icon('workflow')}<div class="grow"><b>How deploys work:</b> each build produces <code class="mono">stratos/&lt;name&gt;:vN</code> and updates <code class="mono">:latest</code>. In a blueprint, set a Linux instance image to <code class="mono">{{build:&lt;name&gt;}}</code>; every successful build can then auto-deploy a fresh subsystem <code class="mono">&lt;prefix&gt;-vN</code> (non-destructive, older versions keep running). GitHub webhooks are verified with HMAC; CI jobs can send <code class="mono">X-Stratos-Token</code>.</div></div>
      ${builds.length ? `<div class="build-grid">${cards}</div>` : `<div class="card"><div class="empty"><div class="empty-ico">${icon('workflow')}</div><h3>No builds configured</h3><p>Connect a Git repository with a Dockerfile. Stratos clones it, builds the image on the Linux Docker daemon, records logs and commit SHA, and can deploy a linked blueprint with the new image tag.</p><button type="button" class="btn btn-primary" data-build-action="new">${icon('plus')}Create your first build</button></div></div>`}
      <div class="hint" style="margin-top:14px">Builds need <code class="mono">git</code> on the Linux host. Private repositories use the host's git credentials/credential helper (or a public URL). Images built before a failed deploy stay available in Docker.</div>`;

    v.onclick = async (e) => {
      const b = e.target.closest('[data-build-action]');
      if (!b) return;
      const action = b.dataset.buildAction;
      if (action === 'new') { openBuildModal(); return; }
      const build = (state.builds || []).find((x) => x.id === b.dataset.id);
      if (!build) return;
      if (action === 'edit') { openBuildModal(build); return; }
      if (action === 'logs') { openBuildLogsModal(build); return; }
      if (action === 'rotate') {
        const ok = await confirmDialog({ title: `Rotate webhook secret for "${build.name}"?`, message: 'The old GitHub webhook / CI token stops working immediately. Update your webhook or Actions secret with the new value.', confirmLabel: 'Rotate secret', danger: true });
        if (!ok) return;
        try {
          const res = await api(`/builds/${build.id}/rotate-webhook`, { method: 'POST' });
          toast('Webhook secret rotated', 'success'); await viewBuilds(true); showBuildWebhookModal(res, res.webhook_secret);
        } catch (err) { toast(err.message, 'error'); }
        return;
      }
      if (action === 'delete') {
        const ok = await confirmDialog({ title: `Delete build "${build.name}"?`, message: 'The build configuration and webhook are removed. Existing Docker images and deployments are not touched.', confirmLabel: 'Delete build', danger: true });
        if (!ok) return;
        try { await api(`/builds/${build.id}`, { method: 'DELETE' }); toast(`Build "${build.name}" deleted`, 'success'); await viewBuilds(true); } catch (err) { toast(err.message, 'error'); }
        return;
      }
      if (action === 'build') {
        setBtnBusy(b, true);
        try {
          await api(`/builds/${build.id}/build`, { method: 'POST' });
          toast(`Build "${build.name}" queued`, 'info', 2500);
          await viewBuilds(true);
        } catch (err) { toast(err.message, 'error', 5000); setBtnBusy(b, false); }
      }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  async function viewBuilds(soft = false) {
    if (state.route !== 'builds') return;
    if (!soft) setLoading();
    try {
      const [a, b] = await Promise.all([api('/builds'), api('/blueprints')]);
      if (state.route !== 'builds') return;
      state.builds = a.builds || [];
      state.blueprints = b.blueprints || [];
      drawBuilds();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  function openBuildModal(build = null) {
    const isEdit = !!build;
    const bps = state.blueprints || [];
    const bpOpts = `<option value="">None — build the image only</option>` + bps.map((bp) => `<option value="${esc(bp.id)}" ${build && build.deploy_blueprint_id === bp.id ? 'selected' : ''}>${esc(bp.title)} · ${esc(bp.name)}</option>`).join('');
    const body = `<form id="build-form" autocomplete="off" novalidate>
      <div class="form-error" id="build-error">${icon('triangle-alert')}<span></span></div>
      <div class="form-grid">
        <div class="field"><label for="bd-name">Build name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="bd-name" maxlength="30" placeholder="my-api" value="${isEdit ? esc(build.name) : ''}" spellcheck="false" /></div>
        <div class="field"><label for="bd-ref">Git ref / branch</label><input class="input input-mono" id="bd-ref" placeholder="main" value="${isEdit ? esc(build.ref) : 'main'}" spellcheck="false" /></div>
      </div>
      <div class="field"><label for="bd-repo">Repository URL</label><input class="input input-mono" id="bd-repo" placeholder="https://github.com/owner/repo.git" value="${isEdit ? esc(build.repo_url) : ''}" spellcheck="false" /><div class="hint">Public or private HTTPS/SSH Git URL. The Linux host runs <code class="mono">git clone --depth 1</code> (file:// works for local tests).</div></div>
      <div class="form-grid">
        <div class="field"><label for="bd-dockerfile">Dockerfile path</label><input class="input input-mono" id="bd-dockerfile" placeholder="Dockerfile" value="${isEdit ? esc(build.dockerfile) : 'Dockerfile'}" spellcheck="false" /></div>
        <div class="field"><label for="bd-context">Build context</label><input class="input input-mono" id="bd-context" placeholder="." value="${isEdit ? esc(build.context_dir) : '.'}" spellcheck="false" /></div>
      </div>
      <div class="form-section-label">Automatic deployment <span style="text-transform:none;letter-spacing:0;font-weight:450">(optional)</span></div>
      <div class="form-grid">
        <div class="field"><label for="bd-bp">Blueprint to deploy after each successful build</label><select class="input" id="bd-bp">${bpOpts}</select></div>
        <div class="field"><label for="bd-prefix">Subsystem prefix <span class="opt">optional · default blueprint name</span></label><input class="input input-mono" id="bd-prefix" placeholder="my-stack" value="${isEdit ? esc(build.deploy_subsystem_prefix || '') : ''}" maxlength="30" spellcheck="false" /></div>
      </div>
      <div class="form-inline-note">${icon('info')}<div>To deploy this build with a blueprint, set the instance image to <code class="mono">{{build:&lt;build name&gt;}}</code>. Each successful build deploys a new subsystem <code class="mono">&lt;prefix&gt;-vN</code> with the new image tag; existing subsystems are untouched. Build: <code class="mono">${isEdit ? esc(build.image_tag) : 'stratos/<name>'}:vN</code>.</div></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-primary" id="bd-submit">${icon(isEdit ? 'save' : 'plus')}${isEdit ? 'Save build' : 'Create build'}</button></div>
    </form>`;
    openModal({
      title: isEdit ? `Edit build · ${esc(build.name)}` : 'New build', subtitle: 'Clone a Git repository, build its Dockerfile and optionally deploy a blueprint version.', size: 'wide', body,
      onMount(el) {
        const form = el.querySelector('#build-form'); const errBox = el.querySelector('#build-error'); const submit = el.querySelector('#bd-submit');
        form.addEventListener('submit', async (e) => {
          e.preventDefault(); errBox.classList.remove('show');
          const name = el.querySelector('#bd-name').value.trim().toLowerCase();
          if (!/^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/.test(name)) { showFormError(errBox, 'Build name must be 2–30 lowercase letters, numbers or hyphens.'); return; }
          const payload = {
            name, repo_url: el.querySelector('#bd-repo').value.trim(), ref: el.querySelector('#bd-ref').value.trim() || 'main',
            dockerfile: el.querySelector('#bd-dockerfile').value.trim() || 'Dockerfile', context_dir: el.querySelector('#bd-context').value.trim() || '.',
            deploy_blueprint_id: el.querySelector('#bd-bp').value || null, deploy_subsystem_prefix: el.querySelector('#bd-prefix').value.trim() || null,
          };
          if (!payload.repo_url) { showFormError(errBox, 'Repository URL is required.'); return; }
          if (!payload.deploy_blueprint_id) { payload.deploy_blueprint_id = null; payload.deploy_subsystem_prefix = null; }
          setBtnBusy(submit, true);
          try {
            if (isEdit) {
              const res = await api(`/builds/${build.id}`, { method: 'PATCH', body: payload });
              closeModal(); toast(`Build "${res.name}" updated`, 'success'); await viewBuilds(true);
            } else {
              const res = await api('/builds', { method: 'POST', body: payload });
              closeModal(); toast(`Build "${res.name}" created`, 'success'); await viewBuilds(true);
              showBuildWebhookModal(res, res.webhook_secret);
            }
          } catch (err) { showFormError(errBox, err.message); setBtnBusy(submit, false); }
        });
        setTimeout(() => { const n = el.querySelector('#bd-name'); if (n && !isEdit) n.focus(); else el.querySelector('#bd-repo').focus(); }, 40);
      },
    });
  }

  function showBuildWebhookModal(build, secret) {
    const url = `${location.origin}${build.webhook_path}`;
    const curl = `curl -fsS -X POST '${url}' \\\n  -H 'X-Stratos-Token: ${secret}' \\\n  -H 'Content-Type: application/json' \\\n  -d '{"ref":"refs/heads/${build.ref || 'main'}"}'`;
    openModal({
      title: `${icon('key-round')} Build webhook · ${esc(build.name)}`,
      subtitle: 'Use this endpoint for GitHub repository webhooks (HMAC) or any CI system (shared token). Treat the secret like a password.',
      size: 'wide',
      body: `<div class="info-rows" style="margin-bottom:12px">
          <div class="info-row"><span class="k">Webhook URL</span><span class="v"><code class="mono" id="bw-url">${esc(url)}</code> <button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy-target="#bw-url" title="Copy URL">${icon('copy')}</button></span></div>
          <div class="info-row"><span class="k">Branch filter</span><span class="v">push events for <code class="mono">${esc(build.ref || 'main')}</code> only</span></div>
        </div>
        <div class="form-section-label">Secret (shown once — this is a rotated/new value)</div>
        <div class="secret-box"><code id="bw-secret">${esc(secret)}</code><button type="button" class="btn btn-secondary btn-sm" data-copy-target="#bw-secret">${icon('copy')}Copy</button></div>
        <div class="form-section-label" style="margin-top:14px">GitHub repository webhook</div>
        <div class="hint" style="margin:0 0 12px">Repository → Settings → Webhooks → Add webhook. Payload URL = above, Content type = <b>application/json</b>, Secret = the secret above, SSL verification on, event = <b>Just the push event</b>. Stratos verifies <code class="mono">X-Hub-Signature-256</code>.</div>
        <div class="form-section-label">GitHub Actions / any CI (token header)</div>
        <pre class="log-pre" id="bw-curl" style="max-height:none">${esc(curl)}</pre>
        <div class="modal-foot" style="padding:16px 0 0"><button type="button" class="btn btn-secondary" data-copy-target="#bw-curl" style="margin-right:auto">${icon('copy')}Copy curl</button><button type="button" class="btn btn-primary" data-close>Done</button></div>`,
    });
  }

  function openBuildLogsModal(build) {
    let cur = build;
    openModal({
      title: `${icon('file-text')} Build logs · ${esc(build.name)}`,
      subtitle: `stratos/${esc(build.name)}:vN · output keeps the last ~9 KB`,
      size: 'wide',
      body: `<div class="log-toolbar"><span id="bl-status">${buildStatusBadge(cur)} <span class="dim" style="margin-left:6px">${esc(cur.detail || '')}</span></span><button type="button" class="btn btn-secondary btn-sm" id="bl-refresh">${icon('refresh-cw')}Refresh</button></div><pre class="log-pre" id="bl-pre" style="max-height:56vh">${esc(cur.logs || 'Loading logs…')}</pre>`,
      footer: `<button type="button" class="btn btn-primary" data-close>Close</button>`,
      onMount(el) {
        const pre = el.querySelector('#bl-pre'); const status = el.querySelector('#bl-status');
        const load = async () => {
          try {
            cur = await api(`/builds/${build.id}`);
            status.innerHTML = `${buildStatusBadge(cur)} <span class="dim" style="margin-left:6px">${esc(cur.detail || '')}</span>`;
            const stick = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 80;
            pre.textContent = cur.logs || '(no logs yet)';
            if (stick) pre.scrollTop = pre.scrollHeight;
          } catch (err) { pre.textContent = 'Could not load logs: ' + err.message; }
        };
        el.querySelector('#bl-refresh').addEventListener('click', load);
        setTimeout(() => { pre.scrollTop = pre.scrollHeight; }, 30);
      },
    });
  }

  // ---------------------------------------------------------------------------
  // Log search (indexed workload logs, optional Loki forwarding)
  // ---------------------------------------------------------------------------

  function highlightLog(message, q) {
    const text = String(message ?? ''), needle = String(q || '').trim();
    if (!needle) return esc(text);
    const lower = text.toLowerCase(), ln = needle.toLowerCase();
    let out = '', pos = 0, guard = 0;
    while (guard++ < 200) {
      const i = lower.indexOf(ln, pos);
      if (i < 0) break;
      out += esc(text.slice(pos, i)) + `<mark class="log-hl">${esc(text.slice(i, i + needle.length))}</mark>`;
      pos = i + needle.length;
    }
    return out + esc(text.slice(pos));
  }

  function logMinutesLabel(m) {
    return m >= 10080 ? '7 days' : m >= 1440 ? `${Math.round(m / 1440)} day${m >= 2880 ? 's' : ''}` : m >= 60 ? `${Math.round(m / 60)} hour${m >= 120 ? 's' : ''}` : `${m} minutes`;
  }

  function drawLogs() {
    const v = view();
    const f = state.logFilter || { q: '', node: '', source: '', minutes: 1440 };
    const data = state.logData || { entries: [], total: 0, returned: 0 };
    const sources = state.logSources || [];
    const nodeOpts = `<option value="">All nodes</option><option value="linux" ${f.node === 'linux' ? 'selected' : ''}>Linux</option><option value="windows" ${f.node === 'windows' ? 'selected' : ''}>Windows</option>`;
    const srcOpts = `<option value="">All sources</option>` + sources.map((s) => {
      const label = `${s.instance_name || s.source} · ${s.node}${s.subsystem_name ? ' · ' + s.subsystem_name : ''} (${s.lines})`;
      return `<option value="${esc(s.source)}" ${f.source === s.source ? 'selected' : ''}>${esc(label)}</option>`;
    }).join('');
    const mins = [[15, 'Last 15 min'], [60, 'Last hour'], [360, 'Last 6 hours'], [1440, 'Last 24 hours'], [10080, 'Last 7 days']];
    const timeOpts = mins.map(([m, l]) => `<option value="${m}" ${Number(f.minutes) === m ? 'selected' : ''}>${l}</option>`).join('');

    const rows = (data.entries || []).map((e) => `<tr>
      <td style="white-space:nowrap"><span class="mono" style="font-size:11.4px;color:var(--text-2)">${esc(fmtDate(e.ts))}</span><div class="cell-sub" title="${esc(fmtFullDate(e.ts))}">${esc(timeAgo(e.ts))}</div></td>
      <td>${osChip(e.node, 'sm')}</td>
      <td><div class="cell-main" style="font-size:12.5px">${esc(e.instance_name || e.source)}</div><div class="cell-sub mono">${e.subsystem_name ? esc(e.subsystem_name) + ' · ' : ''}${esc(e.source)}</div></td>
      <td><span class="badge ${e.stream === 'stderr' ? 'red' : e.stream === 'log' ? 'gray' : 'blue'}">${esc(e.stream || 'stdout')}</span></td>
      <td><div class="log-msg">${highlightLog(e.message, f.q)}</div></td>
    </tr>`).join('');

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Logs</h1><p class="page-sub">Search workload and build logs indexed by Stratos. Docker container lines are captured with timestamps; Windows process output is deduplicated. Optionally mirrored to Loki.</p></div>
        <div class="page-actions">
          <label class="switch" title="Automatically refresh results every 5 seconds while this page is open and idle">
            <input type="checkbox" id="log-auto" ${state.logAuto ? 'checked' : ''} /><span class="track"></span><span class="sw-label">Auto-refresh 5s</span>
          </label>
        </div>
      </div>
      <section class="card" style="margin-bottom:14px">
        <div class="card-body" style="padding-bottom:14px">
          <form id="log-form" class="log-filters" autocomplete="off">
            <div class="search-box" style="flex:1;min-width:220px">${icon('search')}<input id="log-q" placeholder="Search log messages… (e.g. error, listening, GET /)" value="${esc(f.q || '')}" spellcheck="false" style="width:100%" /></div>
            <select class="input" id="log-node" aria-label="Node">${nodeOpts}</select>
            <select class="input" id="log-source" aria-label="Source">${srcOpts}</select>
            <select class="input" id="log-minutes" aria-label="Time window">${timeOpts}</select>
            <button type="submit" class="btn btn-primary">${icon('search')}Search</button>
            <button type="button" class="btn btn-ghost" data-log-action="clear">Clear</button>
          </form>
          <div class="log-meta">
            <span><b>${data.total || 0}</b> matching line${(data.total || 0) === 1 ? '' : 's'} · showing latest ${data.returned || 0} · window ${esc(logMinutesLabel(Number(f.minutes) || 1440))}${data.query ? ` · “${esc(data.query)}”` : ''}</span>
            <span class="dim">Retention 7 days · Linux shipper ~8s · Windows ~20s · ${sources.length} source${sources.length === 1 ? '' : 's'}</span>
          </div>
        </div>
      </section>
      <section class="card">
        ${rows ? `<div class="table-wrap svc-scroll" style="max-height:62vh"><table class="data log-table"><thead><tr><th>Time</th><th>Node</th><th>Source</th><th>Stream</th><th>Message</th></tr></thead><tbody>${rows}</tbody></table></div>` : data.total ? `<div class="table-empty">No lines to show.</div>` : sources.length ? `<div class="empty sm"><div class="empty-ico">${icon('file-text')}</div><h3>No matching log lines</h3><p>Try a wider time window, another node/source, or clear the search text.</p></div>` : `<div class="empty sm"><div class="empty-ico">${icon('file-text')}</div><h3>No logs indexed yet</h3><p>The log shipper starts automatically and indexes the last 300 lines of each managed workload every few seconds. Launch an instance or run a build, then come back.</p></div>`}
      </section>`;

    v.onsubmit = async (e) => {
      if (e.target && e.target.id === 'log-form') {
        e.preventDefault();
        state.logFilter = {
          q: ($('#log-q') || {}).value || '', node: ($('#log-node') || {}).value || '', source: ($('#log-source') || {}).value || '',
          minutes: Number(($('#log-minutes') || {}).value) || 1440,
        };
        await viewLogs(true);
      }
    };
    v.onchange = async (e) => {
      const id = e.target && e.target.id;
      if (id === 'log-auto') {
        state.logAuto = e.target.checked;
        if (state.logAuto) await viewLogs(true);
      } else if (['log-node', 'log-source', 'log-minutes'].includes(id)) {
        const next = {
          q: ($('#log-q') || {}).value || '', node: ($('#log-node') || {}).value || '', source: ($('#log-source') || {}).value || '',
          minutes: Number(($('#log-minutes') || {}).value) || 1440,
        };
        if (id === 'log-node') next.source = '';  // source list may belong to the previous node
        state.logFilter = next;
        await viewLogs(true);
      }
    };
    v.onclick = async (e) => {
      if (e.target.closest('[data-log-action="clear"]')) {
        state.logFilter = { q: '', node: '', source: '', minutes: 1440 };
        await viewLogs(true);
      }
    };
    v.oninput = null; v.onkeydown = null;
  }

  async function viewLogs(soft = false) {
    if (state.route !== 'logs') return;
    if (!soft) setLoading();
    if (!state.logFilter) state.logFilter = { q: '', node: '', source: '', minutes: 1440 };
    const f = state.logFilter;
    const qs = 'q=' + encodeURIComponent(f.q || '') + '&node=' + encodeURIComponent(f.node || '') + '&source=' + encodeURIComponent(f.source || '') + '&minutes=' + encodeURIComponent(f.minutes || 1440) + '&limit=150';
    try {
      const [a, b] = await Promise.all([api('/logs/search?' + qs), api('/logs/sources')]);
      if (state.route !== 'logs') return;
      state.logData = a;
      state.logSources = b.sources || [];
      drawLogs();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  // ---------------------------------------------------------------------------
  // Access & SSO (GitHub OAuth, Tailscale Serve, Caddy, metrics/Loki endpoints)
  // ---------------------------------------------------------------------------

  function drawAccess() {
    const v = view();
    const st = state.access;
    if (!v || !st) return;
    const bind = st.bind || {}, ts = st.tailscale || {}, ca = st.caddy || {}, gh = (st.settings || {}).github_oauth || {};
    const publicDomain = (st.settings || {}).public_domain || '';
    const tsServeRows = (ts.serve || []).map((e) => `<tr>
      <td><span class="mono" style="font-size:12px">:${esc(e.port)}</span></td>
      <td><code class="mono" style="font-size:11.3px">${esc(e.path || '/')}</code></td>
      <td><code class="mono" style="font-size:11.3px;color:var(--text-2)">${esc(e.proxy || '—')}</code></td>
      <td>${e.funnel ? `<span class="badge red">${icon('globe')}Funnel · public internet</span>` : `<span class="badge green">${icon('lock')}Tailnet only</span>`}</td>
    </tr>`).join('');
    const tsOurs = ts.stratos_enabled;
    const promCfg = `scrape_configs:\n  - job_name: stratos\n${st.metrics.token_required ? '    authorization:\n      credentials: <STRATOS_METRICS_TOKEN>\n' : ''}    static_configs:\n      - targets: ['127.0.0.1:${bind.port || 8080}']\n    # metrics_path defaults to /metrics\n\n# Loki: set STRATOS_LOKI_URL=http://loki:3100 and push goes to /loki/api/v1/push`;
    const mcpCfg = JSON.stringify({ mcpServers: { stratos: { command: 'python3', args: ['/path/to/stratos-control-plane/cli/mcp_server.py'], env: { STRATOS_URL: st.base_url || 'http://127.0.0.1:8080', STRATOS_USERNAME: 'admin', STRATOS_PASSWORD_FILE: '/path/to/stratos/data/admin-password.txt' } } } }, null, 2);

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Access &amp; SSO</h1><p class="page-sub">Put Stratos safely behind HTTPS and single sign-on: Tailscale Serve for tailnet-only access, Caddy for a public domain, and GitHub OAuth for login.</p></div>
        <div class="page-actions"><span class="badge ${bind.loopback_only ? 'green' : 'amber'}"><span class="dot ${bind.loopback_only ? 'green' : 'amber'}"></span>${bind.loopback_only ? 'Bound to loopback' : 'Bound beyond loopback'}</span></div>
      </div>
      ${!bind.loopback_only ? `<div class="notice warn">${icon('triangle-alert')}<div class="grow"><b>Stratos is listening on ${esc(bind.host)}:${esc(bind.port)}.</b> It is reachable from outside this machine over plain HTTP. Put it behind Tailscale Serve / Caddy TLS and enable GitHub OAuth or use a strong admin password.</div></div>` : `<div class="notice info">${icon('lock')}<div class="grow"><b>Stratos listens on ${esc(bind.host)}:${esc(bind.port)} (loopback only).</b> For remote access, enable <b>Tailscale Serve</b> below (tailnet-only HTTPS on port ${esc(ts.port || 8443)}) or run <b>Caddy</b> with a public domain.</div></div>`}
      <div class="access-grid">
        <section class="card">
          <div class="card-head"><div><div class="card-title">${icon('lock')} GitHub OAuth <span class="badge ${gh.enabled ? 'green' : 'gray'}" style="margin-left:4px"><span class="dot ${gh.enabled ? 'green' : ''}"></span>${gh.enabled ? 'Enabled' : 'Disabled'}</span></div><div class="card-sub">Only GitHub usernames on the allowlist can sign in. Everyone else is rejected and audited.</div></div></div>
          <div class="card-body">
            <form id="oauth-form" autocomplete="off" novalidate>
              <div class="form-error" id="oauth-error">${icon('triangle-alert')}<span></span></div>
              <div class="info-rows" style="margin-bottom:12px"><div class="info-row"><span class="k">Authorization callback URL</span><span class="v"><code class="mono" id="oauth-callback" style="font-size:11.4px">${esc(gh.callback_url || '')}</code> <button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy-target="#oauth-callback" title="Copy callback URL">${icon('copy')}</button></span></div></div>
              <div class="form-grid">
                <div class="field"><label for="gh-client-id">GitHub OAuth App client ID</label><input class="input input-mono" id="gh-client-id" value="${esc(gh.client_id || '')}" placeholder="Iv1.0123456789abcdef" spellcheck="false" /></div>
                <div class="field"><label for="gh-secret">Client secret ${gh.client_secret_set ? '<span class="opt">saved — leave blank to keep</span>' : ''}</label><input class="input input-mono" id="gh-secret" type="password" autocomplete="new-password" placeholder="${gh.client_secret_set ? 'Leave blank to keep current secret' : 'GitHub OAuth App client secret'}" spellcheck="false" /></div>
              </div>
              <div class="field"><label for="gh-users">Allowed GitHub usernames <span class="opt">comma separated · no @ needed</span></label><input class="input input-mono" id="gh-users" value="${esc((gh.allowed_users || []).join(', '))}" placeholder="octocat, your-github-handle" spellcheck="false" /></div>
              <label class="check-row"><input type="checkbox" id="gh-enabled" ${gh.enabled ? 'checked' : ''} /><span><span class="cr-main">Enable “Sign in with GitHub”</span><span class="cr-sub">Adds a GitHub button to the login page. Disabling keeps the saved app credentials.</span></span></label>
              <div class="hint" style="margin-bottom:12px">Create a <b>GitHub → Settings → Developer settings → OAuth Apps</b> application. Homepage URL: <code class="mono">${esc(st.base_url || '')}</code>. Authorization callback URL: the value above. Scope requested by Stratos: <code class="mono">read:user</code>. Password login for <code class="mono">admin</code> stays available as a fallback.</div>
              <div style="display:flex;justify-content:flex-end"><button type="submit" class="btn btn-primary" id="oauth-save">${icon('save')}Save GitHub OAuth</button></div>
            </form>
          </div>
        </section>

        <section class="card">
          <div class="card-head"><div><div class="card-title">${icon('globe')} Tailscale Serve <span class="badge ${ts.running ? 'green' : ts.installed ? 'amber' : 'gray'}" style="margin-left:4px"><span class="dot ${ts.running ? 'green' : ts.installed ? 'amber' : ''}"></span>${ts.running ? 'Running' : ts.installed ? 'Not connected' : 'Not installed'}</span></div><div class="card-sub">HTTPS certificate and tailnet-only exposure for Stratos on a dedicated port. Existing mappings are never modified.</div></div></div>
          <div class="card-body">
            ${ts.installed ? `<div class="info-rows" style="margin-bottom:12px">
              <div class="info-row"><span class="k">Tailscale hostname</span><span class="v"><code class="mono" style="font-size:11.6px">${esc(ts.dns_name || ts.hostname || '—')}</code></span></div>
              <div class="info-row"><span class="k">Tailnet IPv4</span><span class="v"><code class="mono" style="font-size:11.6px">${esc(ts.ipv4 || '—')}</code></span></div>
              <div class="info-row"><span class="k">Stratos tailnet URL</span><span class="v">${tsOurs && ts.stratos_url ? `<a class="link mono" style="font-size:11.8px" href="${esc(ts.stratos_url)}" target="_blank" rel="noopener">${esc(ts.stratos_url)}</a> <button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy="${esc(ts.stratos_url)}" title="Copy URL">${icon('copy')}</button>` : '<span class="dim">not enabled</span>'}</span></div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px">
              ${tsOurs ? `<button type="button" class="btn btn-danger" data-access-action="ts-disable">${icon('power')}Disable Stratos on Tailscale</button>` : `<button type="button" class="btn btn-primary" data-access-action="ts-enable" ${ts.running ? '' : 'disabled'}>${icon('globe')}Enable Tailscale Serve on :${esc(ts.port || 8443)}</button>`}
              <span class="hint" style="margin:0;align-self:center">Adds <code class="mono">HTTPS :${esc(ts.port || 8443)} → 127.0.0.1:${esc(bind.port || 8080)}</code> over your tailnet only. No Funnel.</span>
            </div>
            ${(ts.serve || []).length ? `<div class="form-section-label">Current Tailscale Serve mappings on this host</div><div class="table-wrap" style="border:1px solid var(--border);border-radius:10px"><table class="data"><thead><tr><th>Port</th><th>Path</th><th>Proxies to</th><th>Exposure</th></tr></thead><tbody>${tsServeRows}</tbody></table></div>
              ${(ts.serve || []).some((e) => e.funnel) ? `<div class="hint" style="color:#fde68a">${icon('triangle-alert')} A Funnel mapping is public to the internet. Stratos never enables Funnel for itself; manage other mappings with the Tailscale CLI.</div>` : ''}` : `<div class="hint">No Tailscale Serve mappings are configured on this host yet.</div>`}` : `<div class="empty sm"><div class="empty-ico">${icon('globe')}</div><h3>Tailscale CLI not found</h3><p>Install Tailscale on the Linux host and sign in (<code class="mono">tailscale up</code>), then reload this page.</p></div>`}
            ${ts.error ? `<div class="hint" style="color:#fda4af;margin-top:8px">${esc(ts.error)}</div>` : ''}
          </div>
        </section>

        <section class="card">
          <div class="card-head"><div><div class="card-title">${icon('server')} Caddy reverse proxy <span class="badge ${ca.valid ? 'green' : ca.caddy_installed ? 'amber' : 'gray'}" style="margin-left:4px">${ca.valid ? 'Valid Caddyfile' : ca.caddy_installed ? 'Check Caddyfile' : 'Caddy not installed'}</span></div><div class="card-sub">Automatic HTTPS for a public domain, forwarding to 127.0.0.1:${esc(bind.port || 8080)}. Use Tailscale Serve instead if Stratos should stay off the public internet.</div></div></div>
          <div class="card-body">
            <form id="caddy-form" autocomplete="off" novalidate>
              <div class="form-error" id="caddy-error">${icon('triangle-alert')}<span></span></div>
              <div class="field"><label for="ac-domain">Public domain <span class="opt">A/AAAA record → this host · ports 80/443 reachable</span></label>
                <div class="inline-row"><input class="input input-mono" id="ac-domain" placeholder="stratos.example.com" value="${esc(publicDomain)}" spellcheck="false" /><button type="submit" class="btn btn-primary fixed" id="caddy-save">${icon('save')}Save &amp; generate</button></div>
              </div>
            </form>
            <div class="log-toolbar" style="margin-bottom:6px"><span>Generated <code class="mono" style="font-size:11px">data/Caddyfile</code></span><button type="button" class="btn btn-secondary btn-sm" data-copy-target="#caddyfile-pre">${icon('copy')}Copy Caddyfile</button></div>
            <pre class="log-pre" id="caddyfile-pre">${esc(ca.content || '')}</pre>
            <div class="hint" style="margin-top:8px">${ca.caddy_installed ? `Caddy found${ca.valid ? '' : ''}: <code class="mono">${esc(ca.path || 'data/Caddyfile')}</code> — run <code class="mono">caddy run --config ${esc(ca.path || 'data/Caddyfile')}</code>. Validation: ${esc(ca.validation || '')}` : 'Install Caddy, then run <code class="mono">caddy run --config data/Caddyfile</code>.'} If you use a domain, set the OAuth callback URL to <code class="mono">https://&lt;domain&gt;/api/auth/oauth/github/callback</code>.</div>
          </div>
        </section>

        <section class="card">
          <div class="card-head"><div><div class="card-title">${icon('activity')} Metrics &amp; log forwarding</div><div class="card-sub">Scrape Prometheus metrics for Grafana and mirror indexed logs to Loki.</div></div></div>
          <div class="card-body">
            <div class="info-rows" style="margin-bottom:12px">
              <div class="info-row"><span class="k">Prometheus endpoint</span><span class="v"><code class="mono" id="metrics-url" style="font-size:11.6px">${esc(st.metrics.url)}</code> <button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy-target="#metrics-url" title="Copy metrics URL">${icon('copy')}</button></span></div>
              <div class="info-row"><span class="k">Metrics token</span><span class="v">${st.metrics.token_required ? '<span class="badge green">Required · Bearer token</span>' : '<span class="badge amber">Not required (local scrape)</span>'}</span></div>
              <div class="info-row"><span class="k">Loki forwarding</span><span class="v">${st.loki.configured ? '<span class="badge green">Configured via STRATOS_LOKI_URL</span>' : '<span class="badge gray">Not configured</span>'}</span></div>
            </div>
            <div class="form-section-label">Prometheus scrape config (Grafana can use Prometheus as datasource)</div>
            <pre class="log-pre" id="prom-config" style="max-height:none">${esc(promCfg)}</pre>
            <div class="hint" style="margin-top:8px">Set <code class="mono">STRATOS_METRICS_TOKEN</code> to require <code class="mono">Authorization: Bearer …</code> on <code class="mono">/metrics</code> (restart Stratos to apply). Set <code class="mono">STRATOS_LOKI_URL</code> to push new log lines to Loki's <code class="mono">/loki/api/v1/push</code>; local search keeps working regardless. Persisted node history and indexed logs are retained 7 days. See <code class="mono">examples/monitoring/</code> for a Compose stack.</div>
          </div>
        </section>
      </div>
      <section class="card" style="margin-top:14px">
        <div class="card-head"><div><div class="card-title">${icon('terminal')} Automation: CLI &amp; MCP server</div><div class="card-sub">Scripts, CI jobs and AI agents (OpenCode, Claude Desktop, Cursor) can drive Stratos through the bundled stdlib-only client and MCP server.</div></div></div>
        <div class="card-body">
          <div class="grid-half">
            <div><div class="form-section-label">CLI examples</div><pre class="log-pre" style="max-height:none">${esc("cli/stratos status\ncli/stratos deploy cross-os-starter --name my-stack\ncli/stratos launch my-stack web --template nginx --publish\ncli/stratos build my-api --watch\ncli/stratos logs --search error --node linux\ncli/stratos jobs   # then: cli/stratos run-job <name>")}</pre></div>
            <div><div class="form-section-label">MCP server config (stdio)</div><pre class="log-pre" style="max-height:none">${esc(mcpCfg)}</pre></div>
          </div>
          <div class="hint" style="margin-top:10px">The CLI and MCP server authenticate with <code class="mono">STRATOS_URL</code> + <code class="mono">STRATOS_USERNAME</code> + <code class="mono">STRATOS_PASSWORD</code> or <code class="mono">STRATOS_PASSWORD_FILE</code> (default: <code class="mono">data/admin-password.txt</code> next to the scripts). 24 tools are exposed, including <code class="mono">deploy_blueprint</code>, <code class="mono">launch_instance</code>, <code class="mono">search_logs</code>, <code class="mono">health_summary</code>, <code class="mono">run_job</code> and <code class="mono">start_build</code>.</div>
        </div>
      </section>`;

    v.onsubmit = async (e) => {
      const form = e.target;
      if (!form) return;
      if (form.id === 'oauth-form') {
        e.preventDefault();
        const errBox = $('#oauth-error'); errBox.classList.remove('show');
        const ghBody = { client_id: $('#gh-client-id').value.trim(), allowed_users: $('#gh-users').value.trim(), enabled: $('#gh-enabled').checked };
        const sec = $('#gh-secret').value.trim(); if (sec) ghBody.client_secret = sec;
        const btn = $('#oauth-save'); setBtnBusy(btn, true);
        try {
          await api('/access/settings', { method: 'PATCH', body: { github_oauth: ghBody } });
          toast(ghBody.enabled ? 'GitHub OAuth enabled — sign in with GitHub will appear on the login page' : 'GitHub OAuth settings saved', 'success');
          await viewAccess(true);
        } catch (err) { showFormError(errBox, err.message); setBtnBusy(btn, false); }
      } else if (form.id === 'caddy-form') {
        e.preventDefault();
        const errBox = $('#caddy-error'); errBox.classList.remove('show');
        const btn = $('#caddy-save'); setBtnBusy(btn, true);
        try {
          await api('/access/settings', { method: 'PATCH', body: { public_domain: $('#ac-domain').value.trim() } });
          toast('Caddyfile saved', 'success'); await viewAccess(true);
        } catch (err) { showFormError(errBox, err.message); setBtnBusy(btn, false); }
      }
    };
    v.onclick = async (e) => {
      const btn = e.target.closest('[data-access-action]');
      if (!btn) return;
      const action = btn.dataset.accessAction;
      const enable = action === 'ts-enable';
      const ok = await confirmDialog({
        title: enable ? 'Enable Stratos on Tailscale Serve?' : 'Disable Stratos on Tailscale Serve?',
        message: enable ? `Stratos will be reachable inside your tailnet at HTTPS port ${ts.port || 8443} through Tailscale Serve, proxying to 127.0.0.1:${bind.port || 8080}. Existing mappings on other ports (such as 443) are left untouched, and Funnel is not enabled for Stratos.`
                      : `Removes only the STRATOS HTTPS :${ts.port || 8443} mapping. Other Tailscale Serve/Funnel mappings on this host stay as they are.`,
        confirmLabel: enable ? 'Enable tailnet HTTPS' : 'Disable Stratos mapping', danger: !enable,
      });
      if (!ok) return;
      setBtnBusy(btn, true);
      try {
        const res = await api('/access/tailscale/serve', { method: enable ? 'POST' : 'DELETE' });
        toast(enable ? `Tailscale Serve enabled${res.stratos_url ? ' — ' + res.stratos_url : ''}` : 'Stratos Tailscale mapping removed', 'success', 5200);
        await viewAccess(true);
      } catch (err) { toast(err.message, 'error', 6500); setBtnBusy(btn, false); }
    };
    v.onchange = null; v.oninput = null;
  }

  async function viewAccess(soft = false) {
    if (state.route !== 'access') return;
    if (!soft) setLoading();
    try {
      const st = await api('/access/status');
      if (state.route !== 'access') return;
      state.access = st;
      drawAccess();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  // ---------------------------------------------------------------------------
  // Discovery & Create
  // ---------------------------------------------------------------------------

  const DISC_KIND_META = {
    service: { icon: 'layers', label: 'Service' },
    container: { icon: 'container', label: 'Container' },
    image: { icon: 'box', label: 'Image' },
    app: { icon: 'package', label: 'App' },
  };

  function discState() {
    if (!state.discoveryFilter) state.discoveryFilter = { q: '', node: 'all', kind: 'all' };
    if (!state.discoveryLimit) state.discoveryLimit = 120;
    return state.discoveryFilter;
  }

  function discoveryMatches(item) {
    const f = discState();
    if (f.node !== 'all' && item.node !== f.node) return false;
    if (f.kind !== 'all' && item.kind !== f.kind) return false;
    const q = String(f.q || '').trim().toLowerCase();
    if (!q) return true;
    const hay = [
      item.name, item.display_name, item.description, item.source, item.state, item.kind,
      item.image, item.command, item.detail, item.path, item.version,
      (item.notes || []).join(' '), (item.tags || []).join(' '),
    ].join(' ').toLowerCase();
    return hay.includes(q);
  }

  function discoveryStateBadge(item) {
    const st = String(item.state || 'unknown').toLowerCase();
    let cls = 'gray';
    if (st === 'running') cls = 'green';
    else if (st === 'active') cls = 'green';
    else if (st.startsWith('active')) cls = 'green';
    else if (st === 'available') cls = 'teal';
    else if (st === 'installed') cls = 'blue';
    else if (st === 'failed') cls = 'red';
    else if (st) cls = 'amber';
    return `<span class="badge ${cls}"><span class="dot ${cls === 'gray' || cls === 'teal' || cls === 'blue' ? '' : cls}"></span>${esc(item.state || 'unknown')}</span>`;
  }

  function discoveryResultsHTML() {
    const data = state.discovery || { items: [] };
    const all = data.items || [];
    const filtered = all.filter(discoveryMatches);
    const limit = state.discoveryLimit || 120;
    const shown = filtered.slice(0, limit);
    if (!shown.length) {
      return `<div class="empty sm"><div class="empty-ico">${icon('search')}</div><h3>No matching discovered items</h3><p>Try a different search, node or type filter.</p></div>`;
    }
    const rows = shown.map((i) => {
      const km = DISC_KIND_META[i.kind] || { icon: 'box', label: i.kind };
      const details = [];
      if (i.image) details.push(`<span class="mono" style="font-size:11.6px;color:var(--text-2)">${esc(truncate(i.image, 46))}</span>`);
      if (i.path && !i.image) details.push(`<span class="mono dim" style="font-size:11.4px">${esc(truncate(i.path, 52))}</span>`);
      if (i.detail) details.push(`<span class="dim" style="font-size:11.8px">${esc(truncate(i.detail, 72))}</span>`);
      if ((i.ports || []).length) details.push(`<span class="dim" style="font-size:11.4px">ports ${esc(i.ports.join(', '))}</span>`);
      const notes = (i.notes || []).filter(Boolean);
      const noteLine = notes.length ? `<div class="cell-sub" style="color:#d9b56b;margin-top:3px" title="${esc(notes.join(' · '))}">${esc(truncate(notes.join(' · '), 74))}</div>` : '';
      const detailHtml = details.length || noteLine
        ? `<div class="cell-stack"><div>${details.join(' · ')}</div>${noteLine}</div>`
        : '<span class="dim">—</span>';
      const actions = i.managed
        ? `<div class="cell-stack" style="align-items:flex-end"><span class="badge teal" title="${esc(notes.join(' · ') || 'Managed by Stratos')}">${icon('shield-check')}Managed</span>${i.managed_instance_id ? `<span class="mono dim" style="font-size:10.6px;margin-top:3px">${esc(i.managed_instance_id)}</span>` : ''}</div>`
        : `<div class="cell-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-disc-action="instance" data-id="${esc(i.id)}" title="Launch as an instance in an existing subsystem">${icon('box')}Instance</button>
            <button type="button" class="btn btn-primary btn-sm" data-disc-action="subsystem" data-id="${esc(i.id)}" title="Create a new subsystem and launch this item in it">${icon('layers')}Subsystem</button>
          </div>`;
      return `<tr>
        <td><div class="cell-entity"><span class="cell-ico">${icon(km.icon)}</span><div class="cell-stack"><div class="cell-main">${esc(i.display_name || i.name)}</div><div class="cell-sub mono">${esc(i.source)}${i.version ? ' · ' + esc(i.version) : ''}</div></div></div></td>
        <td>${osChip(i.node)}</td>
        <td><span class="badge gray">${esc(km.label)}</span></td>
        <td>${discoveryStateBadge(i)}</td>
        <td>${detailHtml}</td>
        <td class="actions">${actions}</td>
      </tr>`;
    }).join('');
    const remaining = filtered.length - shown.length;
    return `<div class="table-wrap"><table class="data">
      <thead><tr><th>Discovered item</th><th>Node</th><th>Type</th><th>State</th><th>Details</th><th class="actions">Launch as</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <div class="toolbar" style="border-top:1px solid var(--border);border-bottom:0">
      <div class="dim" style="font-size:12px">Showing ${shown.length} of ${filtered.length} matching item${filtered.length === 1 ? '' : 's'} · ${all.length} discovered total</div>
      ${remaining > 0 ? `<button type="button" class="btn btn-secondary btn-sm" data-disc-action="more">${icon('chevron-down')}Show ${Math.min(120, remaining)} more</button>` : ''}
    </div>`;
  }

  function drawDiscovery() {
    const v = view();
    if (!v || !state.discovery) return;
    const data = state.discovery;
    const sum = data.summary || {};
    const lin = sum.linux || {};
    const winS = sum.windows || {};
    const f = discState();
    const items = data.items || [];
    const base = items.filter((i) => f.node === 'all' || i.node === f.node);
    const nodeTabs = [['all', 'All nodes', items.length], ['linux', 'Linux', items.filter((i) => i.node === 'linux').length], ['windows', 'Windows', items.filter((i) => i.node === 'windows').length]]
      .map(([k, label, n]) => `<button type="button" class="pill-tab ${f.node === k ? 'active' : ''}" data-disc-node="${k}">${label}<span class="n">${n}</span></button>`).join('');
    const kindTabs = [['all', 'All', base.length], ['service', 'Services', base.filter((i) => i.kind === 'service').length], ['container', 'Containers', base.filter((i) => i.kind === 'container').length], ['image', 'Images', base.filter((i) => i.kind === 'image').length], ['app', 'Apps', base.filter((i) => i.kind === 'app').length]]
      .map(([k, label, n]) => `<button type="button" class="pill-tab ${f.kind === k ? 'active' : ''}" data-disc-kind="${k}">${label}<span class="n">${n}</span></button>`).join('');
    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">Discovery &amp; Create</h1><p class="page-sub">Scan what this OS actually has installed — systemd services, Docker containers and images, desktop apps, Windows services and installed programs — then launch any item as a new <b>subsystem</b> or as an <b>instance</b> inside an existing one.</p></div>
        <div class="page-actions"><button type="button" class="btn btn-secondary" data-disc-action="refresh">${icon('refresh-cw')}Rescan OS</button></div>
      </div>
      <div class="stats-grid">
        ${statCard('search', 'Discovered items', String(sum.total || 0), `<b>${lin.systemd || 0}</b> systemd · <b>${lin.containers || 0}</b> containers · <b>${lin.images || 0}</b> images · <b>${lin.apps || 0}</b> Linux apps`, '#5eead4')}
        ${statCard('app-window', 'Windows inventory', String((winS.services || 0) + (winS.apps || 0)), `<b>${winS.services || 0}</b> services · <b>${winS.apps || 0}</b> installed apps`, '#60a5fa')}
        ${statCard('zap', 'Launch-ready', String(sum.launch_ready || 0), 'Docker containers/images with launch defaults', '#a78bfa')}
        ${statCard('shield-check', 'Already managed', String(sum.managed || 0), 'Discovered items owned by Stratos', '#fbbf24')}
      </div>
      ${data.windows_error ? `<div class="notice warn">${icon('triangle-alert')}<div class="grow"><b>Windows discovery incomplete.</b> ${esc(data.windows_error)}</div></div>` : ''}
      <div class="notice info">${icon('info')}<div class="grow"><b>How launching works:</b> every item can start a <b>new subsystem</b> named after it, or become an <b>instance</b> in a subsystem you already have. Docker containers and images are pre-filled with their image, command, networking and port hints; native systemd services, desktop apps and Windows programs are listed too — type a container image or PowerShell command in the launch dialog to create a managed Stratos copy of them. Items already labeled <code class="mono">stratos.managed=true</code> are marked as managed.</div></div>
      <section class="card">
        <div class="toolbar">
          <div class="toolbar-left"><div class="pill-tabs">${nodeTabs}</div><div class="pill-tabs">${kindTabs}</div></div>
          <div class="toolbar-right">
            <input class="input" id="disc-q" value="${esc(f.q || '')}" placeholder="Search services, apps, images…" style="width:230px" spellcheck="false" />
          </div>
        </div>
        <div id="disc-results">${discoveryResultsHTML()}</div>
      </section>`;
  }

  function bindDiscoveryHandlers() {
    const v = view();
    if (!v) return;
    v.oninput = (e) => {
      if (e.target && e.target.id === 'disc-q') {
        discState().q = e.target.value;
        state.discoveryLimit = 120;
        const host = $('#disc-results');
        if (host) host.innerHTML = discoveryResultsHTML();
      }
    };
    v.onclick = async (e) => {
      const nodeBtn = e.target.closest('[data-disc-node]');
      if (nodeBtn) { discState().node = nodeBtn.dataset.discNode || 'all'; state.discoveryLimit = 120; drawDiscovery(); return; }
      const kindBtn = e.target.closest('[data-disc-kind]');
      if (kindBtn) { discState().kind = kindBtn.dataset.discKind || 'all'; state.discoveryLimit = 120; drawDiscovery(); return; }
      const btn = e.target.closest('[data-disc-action]');
      if (!btn) return;
      const action = btn.dataset.discAction;
      if (action === 'refresh') {
        const ic = btn.querySelector('svg.icon'); if (ic) ic.classList.add('spin');
        state.discoveryDirty = true;
        await viewDiscovery(true);
        const ic2 = btn.querySelector('svg.icon'); if (ic2) ic2.classList.remove('spin');
        return;
      }
      if (action === 'more') {
        state.discoveryLimit = (state.discoveryLimit || 120) + 120;
        const host = $('#disc-results');
        if (host) host.innerHTML = discoveryResultsHTML();
        return;
      }
      if (action === 'instance' || action === 'subsystem') {
        const item = ((state.discovery || {}).items || []).find((x) => x.id === btn.dataset.id);
        if (item) await openDiscoveryLaunchModal(item, action);
      }
    };
    v.onchange = null;
    v.onsubmit = null;
  }

  async function viewDiscovery(soft = false) {
    if (state.route !== 'discovery') return;
    if (!soft) setLoading();
    const force = !!state.discoveryDirty;
    state.discoveryDirty = false;
    try {
      const data = await api('/discovery' + (force ? '?force=1' : ''));
      if (state.route !== 'discovery') return;
      state.discovery = data;
      drawDiscovery();
      bindDiscoveryHandlers();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  async function openDiscoveryLaunchModal(item, mode) {
    const d = item.defaults || {};
    const node = (d.node || item.node || 'linux') === 'windows' ? 'windows' : 'linux';
    const isWin = node === 'windows';
    let subs = [], vols = [];
    try {
      const [a, b] = await Promise.all([api('/subsystems'), api('/volumes')]);
      subs = a.subsystems || []; vols = b.volumes || [];
    } catch (err) { toast(err.message, 'error'); return; }
    if (mode === 'instance' && !subs.length) {
      toast('No subsystems yet — use the Subsystem button to create one first.', 'info');
      return;
    }
    const km = DISC_KIND_META[item.kind] || { icon: 'box', label: item.kind };
    const subOptions = subs.map((s) => `<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.id)}</option>`).join('');
    const imageVal = d.image || '';
    const cmdVal = d.command || '';
    const modeVal = d.command_mode === 'argv' ? 'argv' : 'shell';
    const hostNet = !!d.host_network;
    const pubVal = !!d.publish_service && !hostNet;
    const portVal = d.port || '';
    const sizeList = [[0.25, 256, 'Nano · 0.25 vCPU · 256 MB'], [0.5, 512, 'Micro · 0.5 vCPU · 512 MB'], [1, 1024, 'Small · 1 vCPU · 1 GB'], [2, 2048, 'Medium · 2 vCPU · 2 GB']];
    const cpuDefault = Number(d.cpu) || 0.25;
    const memDefault = Number(d.memory_mb) || 256;
    let sizeIdx = 0;
    sizeList.forEach((sz, idx) => { if (Math.abs(sz[0] - cpuDefault) < Math.abs(sizeList[sizeIdx][0] - cpuDefault) && memDefault >= sz[1] - 1) sizeIdx = idx; });
    const sizeOptions = sizeList.map((sz, idx) => `<option value="${sz[0]}|${sz[1]}" ${idx === sizeIdx ? 'selected' : ''}>${esc(sz[2])}</option>`).join('');
    const notes = (item.notes || []).filter(Boolean);
    const descDefault = `Created by Discovery & Create from ${node} ${item.kind} '${item.display_name || item.name}'.`;
    const sourceInfo = `<div class="form-inline-note" style="margin-bottom:14px">${icon(km.icon)}<div><b>${esc(item.display_name || item.name)}</b> · ${esc(node === 'windows' ? 'Windows' : 'Linux')} ${esc(item.kind)} via ${esc(item.source)} · ${esc(item.state || 'unknown')}${item.description ? `<br><span class="dim">${esc(item.description)}</span>` : ''}${notes.length ? `<br><span style="color:#d9b56b">${esc(notes.join(' · '))}</span>` : ''}</div></div>`;
    const targetSection = mode === 'subsystem' ? `
      <div class="form-section-label">New subsystem</div>
      <div class="form-grid">
        <div class="field"><label for="df-subname">Subsystem name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="df-subname" maxlength="30" value="${esc(item.suggested_name || 'app')}" spellcheck="false" /></div>
        <div class="field"><label for="df-subdesc">Description <span class="opt">optional</span></label><input class="input" id="df-subdesc" maxlength="280" value="${esc(descDefault)}" /></div>
      </div>
      <div class="form-grid cols-4">
        <div class="field"><label for="df-q-vcpu">vCPU quota</label><input class="input input-mono" id="df-q-vcpu" type="number" min="0.25" max="128" step="0.25" value="2" /></div>
        <div class="field"><label for="df-q-mem">Memory MB</label><input class="input input-mono" id="df-q-mem" type="number" min="128" max="262144" step="128" value="2048" /></div>
        <div class="field"><label for="df-q-inst">Instances</label><input class="input input-mono" id="df-q-inst" type="number" min="1" max="200" step="1" value="10" /></div>
        <div class="field"><label for="df-q-vol">Volumes</label><input class="input input-mono" id="df-q-vol" type="number" min="0" max="200" step="1" value="10" /></div>
      </div>` : `
      <div class="form-section-label">Target subsystem</div>
      <div class="form-grid">
        <div class="field"><label for="df-sub">Subsystem</label><select class="input" id="df-sub">${subOptions}</select></div>
        <div class="field"><label for="df-vol">Volume <span class="opt">optional</span></label><select class="input" id="df-vol"></select></div>
      </div>
      ${!isWin ? `<div class="field" id="df-mount-wrap" style="display:none"><label for="df-mount">Mount path inside container</label><input class="input input-mono" id="df-mount" value="/data" /></div>` : `<div class="hint" id="df-winvol-hint" style="display:none;margin:-6px 0 12px">The Windows process starts in the volume folder and receives its path in <span class="mono">$env:STRATOS_VOLUME_PATH</span>.</div>`}`;
    const instanceFields = isWin
      ? `<div class="field"><label for="df-wcmd">PowerShell command</label><textarea class="input input-mono" id="df-wcmd" rows="4" spellcheck="false" placeholder="Write-Output 'hello from Windows'; Start-Sleep -Seconds 3600">${esc(cmdVal)}</textarea><div class="hint">${mode === 'subsystem' ? 'Leave blank to create only the subsystem. ' : ''}Runs as a hidden, supervised Windows process; logs appear under Instances.</div></div>`
      : `<div class="form-grid">
          <div class="field"><label for="df-image">Container image ${mode === 'subsystem' ? '<span class="opt">optional — leave blank for subsystem only</span>' : ''}</label><input class="input input-mono" id="df-image" value="${esc(imageVal)}" placeholder="e.g. nginx:alpine" spellcheck="false" /></div>
          <div class="field"><label for="df-cmdmode">Command mode</label><select class="input" id="df-cmdmode"><option value="shell" ${modeVal === 'shell' ? 'selected' : ''}>shell — sh -c</option><option value="argv" ${modeVal === 'argv' ? 'selected' : ''}>argv — exec arguments</option></select></div>
        </div>
        <div class="field"><label for="df-cmd">Command <span class="opt">optional</span></label><input class="input input-mono" id="df-cmd" value="${esc(cmdVal)}" placeholder="e.g. node server.js" spellcheck="false" /></div>
        <div class="form-grid">
          <div class="field"><label for="df-port">Container port <span class="opt">needed to publish</span></label><input class="input input-mono" id="df-port" type="number" min="1" max="65535" value="${esc(portVal)}" /></div>
          <div class="field"><label>Networking</label>
            <label class="check-row" style="margin:0 0 6px"><input type="checkbox" id="df-hostnet" ${hostNet ? 'checked' : ''} /><span>Use host network <span class="opt">raw TCP/UDP access</span></span></label>
            <label class="check-row" style="margin:0"><input type="checkbox" id="df-publish" ${pubVal ? 'checked' : ''} ${hostNet ? 'disabled' : ''} /><span>Publish HTTP service through the gateway</span></label>
          </div>
        </div>`;
    const body = `<form id="disc-launch-form" autocomplete="off" novalidate>
      <div class="form-error" id="df-error">${icon('triangle-alert')}<span></span></div>
      ${sourceInfo}
      ${targetSection}
      <div class="form-section-label">Instance ${mode === 'subsystem' ? '(optional if image / command is blank)' : ''}</div>
      <div class="form-grid">
        <div class="field"><label for="df-name">Instance name <span class="opt">lowercase, hyphens</span></label><input class="input input-mono" id="df-name" maxlength="30" value="${esc(item.suggested_name || 'app')}" spellcheck="false" /></div>
        <div class="field"><label for="df-size">Size</label><select class="input" id="df-size">${sizeOptions}</select></div>
      </div>
      ${instanceFields}
      <div class="field"><label for="df-env">Environment variables <span class="opt">optional · one KEY=value per line</span></label><textarea class="input input-mono" id="df-env" rows="2" spellcheck="false" placeholder="APP_ENV=production"></textarea></div>
      <div class="modal-foot" style="padding:16px 0 0;margin-top:4px">
        <button type="button" class="btn btn-secondary" data-close>Cancel</button>
        <button type="submit" class="btn btn-primary" id="df-submit">${icon(mode === 'subsystem' ? 'layers' : 'play')}${mode === 'subsystem' ? 'Create subsystem' : 'Launch instance'}</button>
      </div>
    </form>`;

    openModal({
      title: mode === 'subsystem' ? `Create subsystem from ${esc(item.display_name || item.name)}` : `Launch ${esc(item.display_name || item.name)} as an instance`,
      subtitle: mode === 'subsystem' ? 'Creates an isolated subsystem, quotas and API key; if a launchable image/command is present it is started inside it.' : 'Adds this discovered item as a new Stratos instance in an existing subsystem.',
      body,
      size: 'wide',
      onMount(el) {
        const form = el.querySelector('#disc-launch-form');
        const errBox = el.querySelector('#df-error');
        const submit = el.querySelector('#df-submit');
        const nameInput = el.querySelector('#df-name');
        const subSel = el.querySelector('#df-sub');
        const volSel = el.querySelector('#df-vol');
        const mountWrap = el.querySelector('#df-mount-wrap');
        const mountInput = el.querySelector('#df-mount');
        const winVolHint = el.querySelector('#df-winvol-hint');
        function syncVolumes() {
          if (!volSel || !subSel) return;
          const sid = subSel.value;
          const allowed = isWin ? ['windows', 'shared'] : ['linux', 'shared'];
          const list = (vols || []).filter((v) => v.subsystem_id === sid && allowed.includes(v.node));
          const noneLabel = isWin ? 'None — no attached volume' : 'None — ephemeral container filesystem';
          volSel.innerHTML = `<option value="">${noneLabel}</option>` + list.map((v) => `<option value="${esc(v.id)}">${esc(v.name)} · ${esc(v.id)}${v.driver === 'drive' ? ' · shared drive' : ''}${v.attached_to ? ' · attached to ' + esc(v.attached_to.name) : ''}</option>`).join('');
          if (mountWrap) mountWrap.style.display = 'none';
          if (winVolHint) winVolHint.style.display = 'none';
        }
        if (volSel && subSel) {
          syncVolumes();
          subSel.addEventListener('change', syncVolumes);
          volSel.addEventListener('change', () => {
            if (isWin) {
              if (mountWrap) mountWrap.style.display = 'none';
              if (winVolHint) winVolHint.style.display = volSel.value ? '' : 'none';
            } else if (mountWrap) {
              mountWrap.style.display = volSel.value ? '' : 'none';
            }
          });
        }
        const hostCb = el.querySelector('#df-hostnet');
        const pubCb = el.querySelector('#df-publish');
        if (hostCb && pubCb) {
          hostCb.addEventListener('change', () => {
            if (hostCb.checked) pubCb.checked = false;
            pubCb.disabled = hostCb.checked;
          });
        }
        nameInput.addEventListener('input', () => {
          const clean = nameInput.value.toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9-]/g, '');
          if (clean !== nameInput.value) nameInput.value = clean;
        });
        const subNameInput = el.querySelector('#df-subname');
        if (subNameInput) subNameInput.addEventListener('input', () => {
          const clean = subNameInput.value.toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9-]/g, '');
          if (clean !== subNameInput.value) subNameInput.value = clean;
        });
        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          errBox.classList.remove('show');
          const re = /^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$/;
          const name = nameInput.value.trim().toLowerCase();
          if (mode === 'instance' && !re.test(name)) {
            showFormError(errBox, 'Instance name must be 2–30 lowercase letters, numbers or hyphens, starting and ending with a letter or number.');
            return;
          }
          if (mode === 'subsystem') {
            const sn = (el.querySelector('#df-subname').value || '').trim().toLowerCase();
            if (!re.test(sn)) { showFormError(errBox, 'Subsystem name must be 2–30 lowercase letters, numbers or hyphens, starting and ending with a letter or number.'); return; }
          }
          let env;
          try { env = S.parseEnvText ? S.parseEnvText(el.querySelector('#df-env').value) : {}; }
          catch (err) { showFormError(errBox, err.message); return; }
          const [cpuS, memS] = (el.querySelector('#df-size').value || '0.25|256').split('|');
          const payload = {
            item_id: item.id, mode, name, node,
            template: d.template || 'custom',
            cpu: Number(cpuS), memory_mb: Number(memS), env,
          };
          if (isWin) {
            payload.command = (el.querySelector('#df-wcmd').value || '');
            if (mode === 'instance' && !payload.command.trim()) { showFormError(errBox, 'Enter the PowerShell command for the Windows process.'); return; }
            if (mode === 'instance' && volSel && volSel.value) payload.volume_id = volSel.value;
          } else {
            payload.image = (el.querySelector('#df-image').value || '').trim();
            payload.command = (el.querySelector('#df-cmd').value || '').trim();
            payload.command_mode = el.querySelector('#df-cmdmode').value || 'shell';
            payload.host_network = !!el.querySelector('#df-hostnet').checked;
            payload.publish_service = !!el.querySelector('#df-publish').checked;
            const portRaw = (el.querySelector('#df-port').value || '').trim();
            if (portRaw) {
              const p = Number(portRaw);
              if (!Number.isInteger(p) || p < 1 || p > 65535) { showFormError(errBox, 'Port must be between 1 and 65535.'); return; }
              payload.port = p;
            }
            if (mode === 'instance' && !payload.image) { showFormError(errBox, 'Enter a container image to launch this as a Linux instance.'); return; }
            if (payload.publish_service && payload.port == null) { showFormError(errBox, 'Enter a container port to publish the service through the gateway.'); return; }
            if (mode === 'instance' && volSel && volSel.value) {
              payload.volume_id = volSel.value;
              payload.mount_path = (mountInput && mountInput.value.trim()) || '/data';
            }
          }
          if (mode === 'instance') {
            payload.subsystem_id = subSel ? subSel.value : '';
          } else {
            payload.subsystem_name = (el.querySelector('#df-subname').value || '').trim().toLowerCase();
            payload.subsystem_description = (el.querySelector('#df-subdesc').value || '').trim();
            payload.quota_vcpu = Number(el.querySelector('#df-q-vcpu').value);
            payload.quota_memory_mb = Number(el.querySelector('#df-q-mem').value);
            payload.quota_instances = Number(el.querySelector('#df-q-inst').value);
            payload.quota_volumes = Number(el.querySelector('#df-q-vol').value);
          }
          setBtnBusy(submit, true);
          try {
            const res = await api('/discovery/launch', { method: 'POST', body: payload });
            closeModal();
            state.discoveryDirty = true;
            if (res.mode === 'subsystem') {
              toast(`Subsystem "${res.subsystem.name}" created${res.instance ? ' · instance ' + res.instance.name + ' launched' : ''}`, 'success');
              if (res.api_key) {
                showApiKeyModal(res.subsystem, res.api_key, { onDone: () => { refreshCurrent(); } });
              } else {
                await refreshCurrent();
              }
            } else {
              toast(`Instance "${res.instance.name}" launched`, 'success');
              await refreshCurrent();
            }
          } catch (err) {
            showFormError(errBox, err.message);
            setBtnBusy(submit, false);
          }
        });
        setTimeout(() => nameInput.focus(), 40);
      },
    });
  }

  // ---------------------------------------------------------------------------
  // AI models (Colibri)
  // ---------------------------------------------------------------------------

  function aiJobActive(job) {
    return !!job && ['queued', 'downloading', 'installing', 'starting', 'building', 'running'].includes(job.state);
  }

  function aiJobTone(state) {
    if (state === 'done') return 'green';
    if (state === 'error') return 'red';
    if (state === 'queued') return 'amber';
    return 'blue';
  }

  function aiTierBadges(tiers) {
    if (!tiers || typeof tiers !== 'object') return '<span class="dim">no estimate</span>';
    return [['gpu', 'GPU'], ['ram', 'RAM'], ['ssd', 'SSD']].map(([k, label]) => {
      const t = tiers[k];
      if (!t || typeof t !== 'object') return '';
      const est = t.est != null ? `${fmtNum(t.est, 1)} tok/s` : (t.est_lo != null ? `${fmtNum(t.est_lo, 1)}–${fmtNum(t.est_hi, 1)} tok/s` : '');
      if (t.fits) return `<span class="badge teal" title="${esc(t.why || '')}">${label}${est ? ' · ' + esc(est) : ' ✓'}</span>`;
      return `<span class="badge gray" title="${esc(t.why || '')}">${label} ✕</span>`;
    }).filter(Boolean).join(' ');
  }

  async function viewAI(soft = false) {
    if (state.route !== 'ai') return;
    if (!soft) setLoading();
    try {
      const data = await api('/ai/overview');
      if (state.route !== 'ai') return;
      state.aiOverview = data;
      state.aiOnline = !!(data.gateway && data.gateway.reachable) || !!(data.control && data.control.reachable);
      syncNav();
      drawAI();
    } catch (err) {
      if (soft) { toast(err.message, 'error'); return; }
      throw err;
    }
  }

  function drawAI() {
    const v = view();
    if (!v) return;
    const d = state.aiOverview || {};
    const cfg = d.config || {};
    const gw = d.gateway || {};
    const ctrl = d.control || {};
    const reg = d.registration || {};
    const catalog = ctrl.catalog || {};
    const machine = ctrl.machine || catalog.machine || {};
    const health = gw.health || {};
    const modelJson = gw.models || {};
    const profile = gw.profile || {};
    const jobs = Array.isArray(ctrl.jobs) ? ctrl.jobs : [];
    const installed = Array.isArray(catalog.installed) ? catalog.installed : [];
    const catalogRows = Array.isArray(catalog.catalog) ? catalog.catalog : [];
    const activePath = catalog.in_use || cfg.model_dir || '';
    const activeTier = catalog.in_use_tier || '';
    const gwUp = !!gw.reachable;
    const ctrlUp = !!ctrl.reachable;
    const svc = reg.service || {};
    const sub = reg.subsystem || {};
    const hc = reg.health_check || {};
    const modelData = Array.isArray(modelJson.data) ? modelJson.data : [];
    const activeInstalled = installed.find((r) => r.in_use || (activePath && r.path === activePath));
    const activeName = (activeInstalled && activeInstalled.name) || (cfg.model && cfg.model.name) || (modelData[0] && modelData[0].id) || 'No model loaded';
    const modelId = (modelData[0] && modelData[0].id) || '';
    const turns = Array.isArray(profile.turns) ? profile.turns : [];
    const lastTurn = turns.length ? turns[turns.length - 1] : null;
    const liveSpeed = lastTurn && Number(lastTurn.wall_s) > 0 ? Number(lastTurn.completion_tokens || 0) / Number(lastTurn.wall_s) : null;
    const measuredEntry = activeInstalled && activeInstalled.measured && typeof activeInstalled.measured === 'object'
      ? (activeInstalled.measured.gpu || activeInstalled.measured.ram) : null;
    const measured = measuredEntry && measuredEntry.tok_s != null ? measuredEntry.tok_s : null;
    const speed = liveSpeed != null ? `${fmtNum(liveSpeed, 2)} tok/s` : (measured != null ? `${fmtNum(measured, 1)} tok/s` : '—');
    const speedMeta = liveSpeed != null ? 'last turn' : (measured != null ? 'measured median' : 'no finished turns yet');
    const sch = health.scheduler || {};
    const sysInfo = health.system || {};
    const bestMap = catalog.best || {};
    const apiBase = reg.api_base_path ? location.origin + reg.api_base_path : ((cfg.gateway_url || '') + '/v1');
    const gpuNames = Array.isArray(machine.gpus) ? machine.gpus.map((g) => g.name).filter(Boolean).join(', ') : (cfg.model && cfg.model.gpu) || '—';
    const bench = machine.bench || {};

    let hcBadge = '<span class="badge gray">not registered</span>';
    if (hc.id) {
      const tone = hc.last_status === 'healthy' ? 'green' : (hc.last_status === 'paused' ? 'gray' : (hc.last_status === 'unhealthy' ? 'red' : 'amber'));
      hcBadge = `<span class="badge ${tone}" title="${esc(hc.last_detail || '')}"><span class="dot ${tone === 'gray' ? '' : tone}"></span>${esc(hc.last_status || 'pending')}</span><span class="cell-sub" style="margin-left:6px">${esc(truncate(hc.last_detail || 'waiting for first probe', 48))}</span>`;
    }

    let notices = '';
    if (!cfg.configured) {
      notices += `<div class="notice warn">${icon('cpu')}<div class="grow"><b>Colibri is not configured on this host.</b> Run <span class="mono">coli setup</span> to install a local model; Stratos picks it up on the next start or with <b>Register service</b>.</div></div>`;
    } else {
      if (!gwUp) notices += `<div class="notice danger">${icon('triangle-alert')}<div class="grow"><b>Colibri gateway is not reachable at <span class="mono">${esc(cfg.gateway_url || '')}</span>.</b>${ctrlUp ? ' Use <b>Start engine</b> below to launch `coli start`.' : ' Start it with <span class="mono">coli start</span> on the Linux host.'}</div></div>`;
      if (!ctrlUp) notices += `<div class="notice warn">${icon('cpu')}<div class="grow"><b>Colibri control server is not reachable at <span class="mono">${esc(cfg.ui_url || '')}</span>.</b> Model catalog, downloads and switching need it — <span class="mono">coli start</span> / <span class="mono">coli web</span> launches the UI beside the gateway on gateway port + 790.</div></div>`;
    }
    notices += `<div class="notice info">${icon('info')}<div class="grow"><b>Switching restarts Colibri's engine.</b> In-flight requests are interrupted and the new model reloads; one model is active at a time and the queue holds ${esc(sch.max_queue != null ? sch.max_queue : 8)} requests. Model downloads are large and stored in <span class="mono">${esc((catalog.roots && catalog.roots[0]) || machine.models_dir || cfg.model_dir || '—')}</span>.</div></div>`;

    const installedHtml = installed.length ? `<div class="table-wrap"><table class="data">
      <thead><tr><th>Model</th><th>Location</th><th>Fit &amp; speed</th><th class="actions">Action</th></tr></thead>
      <tbody>${installed.map((r) => {
        const tiers = (r.tiers && typeof r.tiers === 'object') ? r.tiers : {};
        const use = !!r.in_use || (r.path && activePath && r.path === activePath);
        const fits = (r.complete === false ? [] : ['gpu', 'ram']).filter((t) => tiers[t] && typeof tiers[t] === 'object' && tiers[t].fits);
        const measuredTxt = (r.measured && typeof r.measured === 'object')
          ? Object.entries(r.measured).filter(([, m]) => m && m.tok_s != null).map(([t, m]) => `${t.toUpperCase()} ${fmtNum(m.tok_s, 1)} tok/s`).join(' · ')
          : '';
        let buttons = '';
        if (r.complete === false) {
          buttons = `<span class="badge amber" title="Partial files only — resume the download from the catalog below">Incomplete download</span>`;
        } else if (use) {
          buttons = `<span class="badge green"><span class="dot green pulse"></span>In use${activeTier ? ' · ' + esc(activeTier.toUpperCase()) : ''}</span>`;
        } else if (catalog.can_switch) {
          buttons = (fits.length ? fits : ['']).map((t) => `<button type="button" class="btn btn-secondary btn-sm" data-ai-action="use" data-path="${esc(r.path)}" data-tier="${t}" title="Restart Colibri on this model${t ? ' (' + t.toUpperCase() + ' tier)' : ''}">${icon('play')}Use${t ? ' ' + t.toUpperCase() : ''}</button>`).join(' ');
        } else {
          buttons = '<span class="dim">switching unavailable</span>';
        }
        return `<tr>
          <td><div class="cell-stack"><div class="cell-main">${esc(r.name || r.id)}</div><div class="cell-sub">${esc(r.family || '')}${r.arch ? ' · ' + esc(r.arch) : ''}${r.complete === false ? ' · <span style="color:#fde68a">incomplete download</span>' : ''}</div></div></td>
          <td><span class="mono" style="font-size:11.5px">${esc(r.path || '—')}</span></td>
          <td><div class="cell-actions" style="justify-content:flex-start;flex-wrap:wrap">${aiTierBadges(r.tiers)}</div>${measuredTxt ? `<div class="cell-sub">measured: ${esc(measuredTxt)}</div>` : ''}</td>
          <td class="actions"><div class="cell-actions">${buttons}</div></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>` : `<div class="empty sm" style="padding:26px 8px"><div class="empty-ico">${icon('box')}</div><h3>No complete models on disk</h3><p>Download one from the catalog below.</p></div>`;

    const catalogHtml = catalogRows.length ? `<div class="table-wrap"><table class="data">
      <thead><tr><th>Model</th><th>Estimated fit on this machine</th><th class="actions">Action</th></tr></thead>
      <tbody>${catalogRows.map((r) => {
        const inst = typeof r.installed === 'string' ? r.installed : '';
        const tiers = (r.tiers && typeof r.tiers === 'object') ? r.tiers : {};
        const fitTier = ['gpu', 'ram'].find((t) => tiers[t] && typeof tiers[t] === 'object' && tiers[t].fits) || '';
        const isActive = inst && activePath && inst === activePath;
        const bestFor = Object.entries(bestMap).filter(([, id]) => id === r.id).map(([t]) => t.toUpperCase());
        let action = '';
        if (inst) {
          action = isActive ? '<span class="badge green">In use</span>'
            : (catalog.can_switch ? `<button type="button" class="btn btn-secondary btn-sm" data-ai-action="use" data-path="${esc(inst)}" data-tier="${fitTier}">${icon('play')}Use${fitTier ? ' ' + fitTier.toUpperCase() : ''}</button>` : '<span class="badge blue">Downloaded</span>');
        } else {
          const resume = !!r.partial;
          action = `<button type="button" class="btn btn-secondary btn-sm" data-ai-action="download" data-id="${esc(r.id)}" title="${resume ? esc('Resume from ' + r.partial) : ''}">${icon(resume ? 'rotate-cw' : 'download')}${resume ? 'Resume download' : 'Download'}</button>`;
        }
        return `<tr>
          <td><div class="cell-stack"><div class="cell-main">${esc(r.name || r.id)}</div><div class="cell-sub">${esc(truncate(r.summary || r.repo || '', 96))}</div></div></td>
          <td><div class="cell-actions" style="justify-content:flex-start;flex-wrap:wrap">${aiTierBadges(r.tiers)}${bestFor.length ? `<span class="badge violet" title="Best estimated fit for ${esc(bestFor.join('/'))}">Best · ${esc(bestFor.join('/'))}</span>` : ''}</div>${r.why || r.reason ? `<div class="cell-sub">${esc(truncate(String(r.why || r.reason), 84))}</div>` : ''}</td>
          <td class="actions"><div class="cell-actions">${action}</div></td>
        </tr>`;
      }).join('')}</tbody>
    </table></div>` : `<div class="empty sm" style="padding:24px 8px"><div class="empty-ico">${icon('cpu')}</div><h3>Catalog unavailable</h3><p>The Colibri control server computes what fits this machine.</p></div>`;

    const jobsHtml = jobs.length ? `<div class="ai-jobs">${jobs.map((j) => {
      const active = aiJobActive(j);
      const total = Number(j.total || 0);
      const done = Number(j.done || 0);
      const pct = total > 0 ? Math.min(100, Math.max(0, (100 * done) / total)) : null;
      const bits = [];
      if (j.state === 'downloading' && total) bits.push(`${(done / 1e9).toFixed(2)} / ${(total / 1e9).toFixed(2)} GB`);
      if (j.rate) bits.push(`${(Number(j.rate) / 1e6).toFixed(1)} MB/s`);
      if (j.eta != null) bits.push(`eta ${Math.max(1, Math.round(Number(j.eta) / 60))} min`);
      if (j.msg) bits.push(j.msg);
      if (j.dest && !j.msg) bits.push(j.dest);
      if (j.file) bits.push(j.file);
      return `<div class="ai-job">
        <div class="ai-job-top"><span class="cell-main" style="font-size:12.8px">${esc(j.title || j.name || j.id)}</span><span class="badge ${aiJobTone(j.state)}">${esc(j.state || 'queued')}</span><span class="badge gray">${esc(j.kind || 'job')}</span>
          ${active ? `<button type="button" class="btn btn-ghost btn-icon btn-sm danger" data-ai-action="cancel" data-job="${esc(j.id)}" title="Cancel job" aria-label="Cancel job">${icon('x')}</button>` : ''}
        </div>
        ${pct != null ? `<div class="ai-progress"><div class="ai-progress-bar" style="width:${pct.toFixed(1)}%"></div></div>` : ''}
        <div class="run-sub"><span class="mono" style="font-size:11px">${esc(String(j.id || '').slice(0, 8))}</span>${bits.length ? ' · ' + esc(truncate(bits.join(' · '), 160)) : ''}</div>
      </div>`;
    }).join('')}</div>` : `<div class="empty sm" style="padding:20px 8px"><div class="empty-ico">${icon('download')}</div><h3>No jobs</h3><p>Model downloads and switch jobs appear here with live progress.</p></div>`;

    const engineBtns = gwUp
      ? `<button type="button" class="btn btn-secondary btn-sm" data-ai-action="engine" data-op="restart">${icon('rotate-cw')}Restart engine</button>
         <button type="button" class="btn btn-secondary btn-sm" data-ai-action="engine" data-op="stop" title="Stop Colibri gateway">${icon('square')}Stop</button>`
      : `<button type="button" class="btn btn-primary btn-sm" data-ai-action="engine" data-op="start">${icon('play')}Start engine</button>`;

    v.innerHTML = `
      <div class="page-head">
        <div><h1 class="page-title">AI models</h1><p class="page-sub">Colibri's local LLM runtime: OpenAI-compatible gateway behind the Stratos gateway, installed models, catalog fit for this machine, downloads and model switching.</p></div>
        <div class="page-actions">
          ${cfg.ui_url ? `<a class="btn btn-secondary" href="${esc(cfg.ui_url)}" target="_blank" rel="noopener">${icon('external-link')}Colibri UI</a>` : ''}
          ${cfg.configured ? `<button type="button" class="btn btn-primary" data-ai-action="measure" title="Re-measure CPU, RAM, GPU, disk and bandwidth">${icon('gauge')}Measure machine</button>` : ''}
        </div>
      </div>
      ${notices}
      <div class="stats-grid">
        ${statCard('cpu', 'Engine', gwUp ? 'Online' : 'Offline', `Colibri · ${esc(health.arch || (cfg.model && cfg.model.family) || '—')}`, gwUp ? '#34d399' : '#fb7185')}
        ${statCard('box', 'Active model', `<span style="font-size:14px">${esc(activeName)}</span>`, `${activeTier ? 'tier ' + esc(activeTier.toUpperCase()) + ' · ' : ''}${esc(modelId || (cfg.model && cfg.model.name) || '')}`, '#a78bfa')}
        ${statCard('zap', 'Speed', esc(speed), esc(speedMeta), '#2dd4bf')}
        ${statCard('message-square', 'Queue', `${Number(sch.active || 0)} active · ${Number(sch.queued || 0)} queued`, `capacity ${sch.capacity != null ? sch.capacity : '—'} · ${health.kv_slots != null ? health.kv_slots : '—'} KV slots · ${Number(health.engine_restarts || 0)} restarts`, '#60a5fa')}
      </div>
      <div class="grid-half" style="margin-bottom:14px">
        <section class="card">
          <div class="card-head"><div><div class="card-title">Gateway &amp; registration</div><div class="card-sub">Host service in subsystem <b>${esc(sub.name || cfg.subsystem || 'ai')}</b> · service <b>${esc(svc.slug || cfg.service || 'colibri')}</b></div></div><span class="badge ${gwUp ? 'green' : 'red'}"><span class="dot ${gwUp ? 'green pulse' : 'red'}"></span>${gwUp ? 'Reachable' : 'Unreachable'}</span></div>
          <div class="card-body">
            <div class="ai-kv"><span class="ai-k">OpenAI base URL</span><div class="cell-actions" style="justify-content:flex-start"><code class="mono" style="font-size:11.5px">${esc(apiBase)}</code>${reg.api_base_path ? `<button type="button" class="btn btn-ghost btn-icon btn-sm" data-copy="${esc(apiBase)}" title="Copy API base URL" aria-label="Copy API base URL">${icon('copy')}</button>` : ''}</div></div>
            <div class="ai-kv"><span class="ai-k">Health check</span><div>${hcBadge}${hc.interval_s ? `<span class="cell-sub" style="margin-left:6px">every ${esc(hc.interval_s)}s${hc.auto_restart ? ' · auto-restart on' : ''}</span>` : ''}</div></div>
            <div class="ai-kv"><span class="ai-k">Local gateway</span><span class="mono" style="font-size:12px">${esc(cfg.gateway_url || '—')}${cfg.gateway_port ? ' · port ' + esc(cfg.gateway_port) : ''}</span></div>
            <div class="ai-kv"><span class="ai-k">Control server</span><span class="mono" style="font-size:12px">${esc(cfg.ui_url || '—')}</span></div>
            <div class="ai-kv"><span class="ai-k">Context</span><span>${health.context_tokens ? esc(fmtNum(health.context_tokens, 0)) + ' tokens' : '—'}${(health.capabilities || []).length ? ' · ' + esc(health.capabilities.join(', ')) : ''}</span></div>
            <div class="ai-actions">
              ${cfg.configured ? engineBtns : ''}
              ${(!reg.registered && cfg.configured) ? `<button type="button" class="btn btn-secondary btn-sm" data-ai-action="register">${icon('link-2')}Register service</button>` : ''}
            </div>
          </div>
        </section>
        <section class="card">
          <div class="card-head"><div><div class="card-title">Host &amp; machine</div><div class="card-sub">What Colibri measures on this Linux host</div></div><span class="badge gray">${esc((cfg.model && cfg.model.backend) || 'backend n/a')}</span></div>
          <div class="card-body">
            <div class="ai-kv"><span class="ai-k">CPU</span><span>${esc(machine.cpu || '—')}${machine.cores ? ` · ${esc(machine.cores)} cores` : ''}${machine.physical_cores ? ` (${esc(machine.physical_cores)} physical)` : ''}</span></div>
            <div class="ai-kv"><span class="ai-k">Memory</span><span>${machine.ram_total_gb != null ? esc(fmtNum(machine.ram_total_gb, 1)) + ' GB total · ' + esc(fmtNum(machine.ram_avail_gb, 1)) + ' GB free' : '—'}${sysInfo.engine_rss_gb != null ? ` · engine RSS ${esc(fmtNum(sysInfo.engine_rss_gb, 2))} GB` : ''}</span></div>
            <div class="ai-kv"><span class="ai-k">GPU</span><span>${esc(gpuNames)}${machine.gpus && machine.gpus[0] && machine.gpus[0].vram_gb != null ? ` · ${esc(fmtNum(machine.gpus[0].vram_gb, 1))} GB VRAM` : ''}</span></div>
            <div class="ai-kv"><span class="ai-k">Models disk</span><span class="mono" style="font-size:12px">${esc((catalog.roots && catalog.roots[0]) || machine.models_dir || cfg.model_dir || '—')}${machine.disk_free_gb != null ? ` · ${esc(fmtNum(machine.disk_free_gb, 0))} GB free` : ''}</span></div>
            <div class="ai-kv"><span class="ai-k">Load</span><span>${sysInfo.load1 != null ? esc(fmtNum(sysInfo.load1, 2)) : '—'}${bench.ram_bw_gbs != null ? ` · RAM ${esc(fmtNum(bench.ram_bw_gbs, 1))} GB/s` : ''}${bench.disk_gbs != null ? ` · disk ${esc(fmtNum(bench.disk_gbs, 2))} GB/s` : ''}</span></div>
            <div class="ai-kv"><span class="ai-k">Engine build</span><span>${esc((cfg.model && cfg.model.family) || '—')} · ${esc((cfg.model && cfg.model.backend) || '—')}${health.arch ? ' · arch ' + esc(health.arch) : ''}</span></div>
          </div>
        </section>
      </div>
      <section class="card" style="margin-bottom:14px">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Installed models</div><div class="card-sub">Complete models on this disk · switching restarts the Colibri gateway on the chosen model</div></div><span class="badge gray">${installed.length}</span></div>
        ${installedHtml}
      </section>
      <section class="card" style="margin-bottom:14px">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Catalog</div><div class="card-sub">Models Colibri can download and run on this machine, with estimated speed per tier</div></div><span class="badge gray">${catalogRows.length}</span></div>
        ${catalogHtml}
      </section>
      <section class="card" style="margin-bottom:14px">
        <div class="card-head" style="padding-bottom:14px"><div><div class="card-title">Jobs</div><div class="card-sub">Downloads and model switches · auto-refreshing</div></div><span class="badge ${jobs.some(aiJobActive) ? 'blue' : 'gray'}">${jobs.length}</span></div>
        <div class="card-body" style="padding-top:10px">${jobsHtml}</div>
      </section>`;

    v.onclick = async (e) => {
      const el = e.target.closest('[data-ai-action]');
      if (!el) return;
      const action = el.dataset.aiAction;
      if (action === 'use') {
        const path = el.dataset.path || '';
        const tier = el.dataset.tier || null;
        const label = path.split('/').filter(Boolean).pop() || path;
        const ok = await confirmDialog({
          title: `Switch Colibri to "${label}"?`,
          message: `Colibri restarts its gateway on ${label}${tier ? ' (' + tier.toUpperCase() + ' tier)' : ''}. In-flight requests are interrupted and the model reloads.`,
          confirmLabel: 'Switch model',
        });
        if (!ok) return;
        setBtnBusy(el, true);
        try {
          await api('/ai/models/use', { method: 'POST', body: { path, tier } });
          toast('Model switch requested', 'success');
          await viewAI(true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(el, false); }
        return;
      }
      if (action === 'download') {
        const id = el.dataset.id || '';
        const row = (catalogRows || []).find((r) => r.id === id) || { name: id };
        const ok = await confirmDialog({
          title: `Download "${row.name || id}"?`,
          message: 'Colibri downloads the model weights from Hugging Face into its models folder. Resume is supported and progress appears under Jobs.',
          confirmLabel: 'Start download',
        });
        if (!ok) return;
        setBtnBusy(el, true);
        try {
          await api('/ai/models/download', { method: 'POST', body: { id } });
          toast(`Download queued for ${row.name || id}`, 'success');
          await viewAI(true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(el, false); }
        return;
      }
      if (action === 'cancel') {
        const job = el.dataset.job || '';
        setBtnBusy(el, true);
        try {
          await api(`/ai/models/jobs/${encodeURIComponent(job)}/cancel`, { method: 'POST' });
          toast('Job cancel requested', 'success');
          await viewAI(true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(el, false); }
        return;
      }
      if (action === 'measure') {
        setBtnBusy(el, true);
        toast('Measuring this machine…', 'info', 2200);
        try {
          await api('/ai/measure', { method: 'POST' });
          toast('Machine benchmark updated', 'success');
          await viewAI(true);
        } catch (err) { toast(err.message, 'error', 6000); setBtnBusy(el, false); }
        return;
      }
      if (action === 'register') {
        setBtnBusy(el, true);
        try {
          await api('/ai/register', { method: 'POST' });
          toast('Colibri registered as an AI service', 'success');
          await viewAI(true);
        } catch (err) { toast(err.message, 'error'); setBtnBusy(el, false); }
        return;
      }
      if (action === 'engine') {
        const op = el.dataset.op || 'restart';
        if (op !== 'start') {
          const ok = await confirmDialog({
            title: `${op === 'stop' ? 'Stop' : 'Restart'} the Colibri engine?`,
            message: op === 'stop'
              ? 'Colibri stops its gateway and unloads the model. The AI service health check will pause until it is started again.'
              : 'Colibri restarts its gateway and reloads the active model. In-flight requests are interrupted.',
            confirmLabel: `${op === 'stop' ? 'Stop' : 'Restart'} engine`,
            danger: op === 'stop',
          });
          if (!ok) return;
        }
        setBtnBusy(el, true);
        toast(`${op === 'stop' ? 'Stopping' : 'Starting'} Colibri…`, 'info', 2400);
        try {
          await api('/ai/engine/action', { method: 'POST', body: { action: op } });
          toast(`Colibri engine ${op}${op === 'stop' ? 'ped' : 'ed'}`, 'success');
          await viewAI(true);
        } catch (err) { toast(err.message, 'error', 7000); setBtnBusy(el, false); }
      }
    };
    v.oninput = null; v.onchange = null; v.onsubmit = null;
  }

  // ---------------------------------------------------------------------------
  // Register routes
  // ---------------------------------------------------------------------------

  routes.overview = { title: 'Mission control', view: viewOverview, tick: () => viewOverview(true), interval: 6000 };
  routes.blueprints = { title: 'Blueprints', view: viewBlueprints };
  routes.builds = {
    title: 'Builds', view: viewBuilds, interval: 3000,
    tick: () => (state.route === 'builds' && (state.builds || []).some((b) => b.active || b.status === 'queued' || b.status === 'building') ? viewBuilds(true) : Promise.resolve()),
  };
  routes.subsystems = { title: 'Subsystems', view: viewSubsystems };
  routes.instances = { title: 'Instances', view: viewInstances, tick: () => viewInstances(true), interval: 7000 };
  routes.services = { title: 'Services', view: viewServices, tick: () => viewServices(true), interval: 6000 };
  routes.discovery = { title: 'Discovery & Create', view: viewDiscovery };
  routes.storage = { title: 'Storage', view: viewStorage };
  routes.ai = { title: 'AI models', view: viewAI, tick: () => viewAI(true), interval: 5000 };
  routes.health = { title: 'Health & alerts', view: viewHealth, tick: () => viewHealth(true), interval: 8000 };
  routes.scheduler = { title: 'Scheduler & backups', view: viewScheduler, tick: () => viewScheduler(true), interval: 10000 };
  routes.secrets = { title: 'Secrets', view: viewSecrets };
  routes.access = { title: 'Access & SSO', view: viewAccess };
  routes.logs = { title: 'Logs', view: viewLogs, tick: () => (state.logAuto ? viewLogs(true) : Promise.resolve()), interval: 5000 };
  routes['node/linux'] = { title: 'Linux node', view: (soft) => viewNode('linux', soft), tick: () => ((state.nodeTab.linux || 'overview') === 'overview' ? viewNode('linux', true) : Promise.resolve()), interval: 6000 };
  routes['node/windows'] = { title: 'Windows node', view: (soft) => viewNode('windows', soft), tick: () => ((state.nodeTab.windows || 'overview') === 'overview' ? viewNode('windows', true) : Promise.resolve()), interval: 6000 };
  routes.terminal = { title: 'Terminal', view: viewTerminal };
  routes.files = { title: 'Files', view: viewFiles };
  routes.activity = { title: 'Activity', view: viewActivity, tick: () => viewActivity(true), interval: 9000 };
})();
