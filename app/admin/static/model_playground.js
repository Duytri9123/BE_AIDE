(() => {
  const agentConfig = document.querySelector('[data-agent-config]');
  const agentRun = document.querySelector('[data-run-agents]');
  if (agentConfig && agentRun) {
    const routingInputs = agentConfig.querySelectorAll('input[name="routing_mode"]');
    const customBox = agentConfig.querySelector('[data-custom-routing]');
    const autoBox = agentConfig.querySelector('[data-auto-routing]');
    const visionSelect = agentConfig.elements.vision_target || agentConfig.elements.connection_id;
    const textSelect = agentConfig.elements.text_target;
    const fileSelect = agentConfig.elements.file_target;
    const saveButton = agentConfig.querySelector('[data-agent-submit]');
    const dirtyStatus = agentConfig.querySelector('[data-agent-dirty]');
    const runStatus = agentRun.querySelector('[data-agent-run-status]');
    const currentMode = () => agentConfig.querySelector('input[name="routing_mode"]:checked')?.value || 'auto';
    const snapshot = () => JSON.stringify([
      currentMode(),
      visionSelect ? visionSelect.value : '',
      textSelect ? textSelect.value : '',
      fileSelect ? fileSelect.value : '',
      new FormData(agentConfig).getAll('agent'),
    ]);
    const savedConfig = snapshot();
    const syncRoutingPanels = () => {
      const isCustom = currentMode() === 'custom';
      if (customBox) customBox.hidden = !isCustom;
      if (autoBox) autoBox.hidden = isCustom;
    };
    const updateConfig = () => {
      syncRoutingPanels();
      const disabledVision = currentMode() === 'custom' && (visionSelect?.selectedOptions?.[0]?.disabled ?? false);
      saveButton.disabled = disabledVision;
      dirtyStatus.textContent = snapshot() === savedConfig ? '' : 'Có thay đổi chưa lưu';
    };
    routingInputs.forEach(r => r.addEventListener('change', updateConfig));
    agentConfig.addEventListener('change', updateConfig);
    syncRoutingPanels();

    const projSelect = agentRun.querySelector('[data-agent-project-select]');
    const fileSelect = agentRun.querySelector('[data-agent-file-select]');
    const projDataEl = agentRun.querySelector('[data-agent-projects]');
    if (projSelect && fileSelect && projDataEl) {
      let projects = [];
      try { projects = JSON.parse(projDataEl.textContent || '[]'); } catch {}
      const syncFiles = (keepVal) => {
        const pid = String(projSelect.value || '');
        const proj = projects.find(p => String(p.id) === pid);
        const current = keepVal !== undefined ? String(keepVal) : fileSelect.value;
        fileSelect.replaceChildren(new Option('Tự động (tệp đầu tiên của dự án)', ''));
        if (proj && Array.isArray(proj.files)) {
          for (const f of proj.files) {
            fileSelect.add(new Option(`#${f.id} · ${f.filename}`, String(f.id), false, String(f.id) === current));
          }
        }
      };
      projSelect.addEventListener('change', () => syncFiles(''));
      syncFiles(fileSelect.dataset.initialFile || '');
    }
    if (typeof bootstrap !== 'undefined' && bootstrap.Tooltip) {
      agentConfig.closest('.agent-config-editor')?.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => {
        new bootstrap.Tooltip(el);
      });
    }

    for (const agentForm of [agentConfig, agentRun]) {
      const button = agentForm.querySelector('[data-agent-submit]');
      const label = button.querySelector('[data-agent-submit-label]');
      const idleLabel = label.textContent;
      agentForm.addEventListener('submit', event => {
        if (button.disabled) {
          event.preventDefault();
          return;
        }
        button.disabled = true;
        button.classList.add('is-pending');
        label.textContent = button.dataset.pendingLabel;
        const feedback = agentForm === agentRun ? runStatus : dirtyStatus;
        feedback.textContent = agentForm === agentRun
          ? 'Đang xử lý ảnh sơ đồ. Kết quả sẽ hiện tại đây.'
          : 'Đang lưu cấu hình agent.';
      });
      window.addEventListener('pageshow', event => {
        if (!event.persisted || !button.classList.contains('is-pending')) return;
        button.classList.remove('is-pending');
        label.textContent = idleLabel;
        if (agentForm === agentConfig) {
          updateConfig();
        } else {
          button.disabled = false;
          runStatus.textContent = '';
        }
      });
    }
    document.querySelector('[data-agent-outcome]')?.focus();
  }

  const chat = document.getElementById('model-playground');
  if (!chat) return;
  const analytics = document.getElementById('playground-usage');
  const choices = JSON.parse(chat.querySelector('[data-playground-connections]').textContent);
  const form = chat.querySelector('form');
  const connection = chat.querySelector('#playground-connection');
  const model = chat.querySelector('#playground-model');
  const message = chat.querySelector('textarea');
  const thread = chat.querySelector('[data-chat-thread]');
  const initialThread = Array.from(thread.childNodes).map(node => node.cloneNode(true));
  const status = chat.querySelector('[data-chat-status]');
  const send = form.querySelector('button[type=submit]');
  const clearBtns = chat.querySelectorAll('[data-clear-chat]');
  const modelPill = chat.querySelector('[data-active-model-label]');
  const pickerBtn = chat.querySelector('[data-model-picker-btn]');
  const modelMenu = chat.querySelector('[data-model-menu]');
  const modelMenuList = chat.querySelector('[data-model-menu-list]');
  const historyToggle = chat.querySelector('[data-history-toggle]');
  const historyDrawer = chat.querySelector('[data-history-drawer]');
  const historyList = chat.querySelector('[data-history-list]');
  const historyBadge = chat.querySelector('[data-history-count]');
  const scrollUsageLink = chat.querySelector('[data-scroll-usage]');
  const fileInput = chat.querySelector('[data-file-input]');
  const attachBtn = chat.querySelector('[data-attach-file-btn]');
  const attachmentsBar = chat.querySelector('[data-attachments-bar]');
  const openBtns = document.querySelectorAll('[data-chatbot-open]');
  const launcherBtn = document.querySelector('.chatbot-launcher-btn');
  const closeBtn = chat.querySelector('[data-chatbot-close]');

  const STORAGE_KEY = 'elquote_admin_chatbot_history_v1';
  const OPEN_STATE_KEY = 'elquote_admin_chatbot_open_v1';
  let serverSessions = [];
  try {
    const rawNode = chat.querySelector('[data-chat-sessions]');
    serverSessions = rawNode ? JSON.parse(rawNode.textContent) : [];
  } catch { serverSessions = []; }

  let sessions = Array.isArray(serverSessions) && serverSessions.length ? serverSessions : (() => {
    try {
      const local = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
      return Array.isArray(local) ? local : [];
    } catch { return []; }
  })();
  let activeSessionId = sessions[0]?.id || '';
  const history = [];
  const pendingFiles = [];
  let busy = false;

  function setDrawerOpen(open) {
    chat.hidden = !open;
    if (launcherBtn) launcherBtn.hidden = open;
    try { localStorage.setItem(OPEN_STATE_KEY, open ? '1' : '0'); } catch {}
    if (open) message.focus();
  }
  openBtns.forEach(btn => btn.addEventListener('click', () => setDrawerOpen(true)));
  closeBtn?.addEventListener('click', () => setDrawerOpen(false));
  try {
    setDrawerOpen(localStorage.getItem(OPEN_STATE_KEY) === '1');
  } catch { setDrawerOpen(false); }

  function refreshControls() {
    send.disabled = busy || !connection.value || !model.value || (!message.value.trim() && pendingFiles.length === 0);
    connection.disabled = busy;
    model.disabled = busy || !connection.value;
    clearBtns.forEach(btn => { btn.disabled = busy; });
    if (modelPill) {
      modelPill.textContent = model.value ? model.value : 'Chưa chọn model';
    }
    if (historyBadge) {
      historyBadge.textContent = String(sessions.length);
      historyBadge.hidden = sessions.length === 0;
    }
  }

  function formatRelativeTime(iso) {
    const diffSec = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
    if (diffSec < 60) return `${diffSec}s ago`;
    const diffMin = Math.round(diffSec / 60);
    if (diffMin < 60) return `${diffMin}m ago`;
    const diffHr = Math.round(diffMin / 60);
    if (diffHr < 24) return `${diffHr}h ago`;
    return `${Math.round(diffHr / 24)}d ago`;
  }

  const BAR_COLORS = ['#6366f1', '#14b8a6', '#f59e0b', '#f43f5e', '#8b5cf6', '#3b82f6'];
  let chartMode = 'tokens';
  let providerMetric = 'tokens';
  let modelMetric = 'tokens';

  function formatCompactNumber(val) {
    if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(val % 1_000_000 === 0 ? 0 : 1)}M`;
    if (val >= 1_000) return `${(val / 1_000).toFixed(val % 1_000 === 0 ? 0 : 1)}k`;
    return String(val);
  }

  function escapeSvg(str) {
    return String(str ?? '').replace(/[&<>"']/g, ch => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[ch]));
  }

  function smoothPath(pts) {
    if (pts.length < 2) return '';
    let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const [x0, y0] = pts[i];
      const [x1, y1] = pts[i + 1];
      const cx = (x0 + x1) / 2;
      d += ` C${cx.toFixed(1)},${y0.toFixed(1)} ${cx.toFixed(1)},${y1.toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`;
    }
    return d;
  }

  function renderChart(recent) {
    const wrap = analytics.querySelector('[data-usage-chart]');
    const summary = analytics.querySelector('[data-chart-summary]');
    if (!wrap) return;
    const buckets = Array.from({length: 24}, (_, hr) => ({
      label: `${String(hr).padStart(2, '0')}:00`,
      val: 0,
    }));
    for (const item of recent || []) {
      const hr = new Date(item.time).getHours();
      if (hr >= 0 && hr < 24) {
        buckets[hr].val += chartMode === 'tokens' ? ((item.input || 0) + (item.output || 0)) : 1;
      }
    }
    const vals = buckets.map(b => b.val);
    const rawMax = Math.max(1, ...vals);
    const niceStep = Math.max(1, Math.ceil(rawMax / 4));
    const maxVal = niceStep * 4;
    const w = Math.max(260, Math.round(wrap.clientWidth || 720));
    const h = Math.max(170, Math.round(wrap.clientHeight || 200));
    const maxLabelLen = formatCompactNumber(maxVal).length;
    const padL = Math.max(36, Math.min(54, 18 + maxLabelLen * 7));
    const padR = 14, padT = 14, padB = 26;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const coords = vals.map((v, i) => [
      padL + (i / 23) * plotW,
      padT + plotH - (v / maxVal) * plotH,
    ]);
    const linePath = smoothPath(coords);
    const areaPath = `${linePath} L${coords[23][0].toFixed(1)},${padT + plotH} L${coords[0][0].toFixed(1)},${padT + plotH} Z`;
    const yTicks = [0, 1, 2, 3, 4].map(i => {
      const val = formatCompactNumber(i * niceStep);
      const y = padT + plotH - (i / 4) * plotH;
      return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${w - padR}" y2="${y.toFixed(1)}" stroke="#e2e8f0" stroke-dasharray="3 3" stroke-width="1"/>
        <text x="${padL - 8}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" fill="#94a3b8" font-size="10.5">${val}</text>`;
    }).join('');
    const xStep = w >= 620 ? 2 : w >= 400 ? 4 : 6;
    const xTicks = buckets.map((b, i) => i % xStep === 0
      ? `<text x="${coords[i][0].toFixed(1)}" y="${h - 7}" text-anchor="middle" fill="#94a3b8" font-size="10.5">${b.label}</text>`
      : '').join('');
    const dots = coords.map(([cx, cy], i) => vals[i] > 0
      ? `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3.2" fill="#6366f1" stroke="#fff" stroke-width="1.5"><title>${buckets[i].label}: ${new Intl.NumberFormat('vi-VN').format(vals[i])}</title></circle>`
      : '').join('');
    wrap.innerHTML = `<svg viewBox="0 0 ${w} ${h}">
      <defs><linearGradient id="usageGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#6366f1" stop-opacity="0.28"/><stop offset="100%" stop-color="#6366f1" stop-opacity="0.02"/></linearGradient></defs>
      ${yTicks}
      ${xTicks}
      <path d="${areaPath}" fill="url(#usageGrad)"/>
      <path d="${linePath}" fill="none" stroke="#6366f1" stroke-width="2" stroke-linecap="round"/>
      ${dots}
    </svg>`;
    if (summary) {
      const total = vals.reduce((a, b) => a + b, 0);
      summary.textContent = `${(recent || []).length} lượt · Tổng ${new Intl.NumberFormat('vi-VN').format(total)} ${chartMode === 'tokens' ? 'tokens' : 'requests'}`;
    }
  }

  function renderSubCharts(recent) {
    const provWrap = analytics.querySelector('[data-by-provider-chart]');
    const modelWrap = analytics.querySelector('[data-top-models-chart]');
    const tableBody = analytics.querySelector('[data-usage-by-model-rows]');
    const byProvider = new Map();
    const byModel = new Map();
    for (const item of recent || []) {
      const pName = item.provider || 'Unknown';
      const pEntry = byProvider.get(pName) || {name: pName, tokens: 0, requests: 0};
      pEntry.tokens += (item.input || 0) + (item.output || 0);
      pEntry.requests += 1;
      byProvider.set(pName, pEntry);

      const mName = item.model || 'Unknown';
      const mEntry = byModel.get(mName) || {
        model: mName, provider: pName, requests: 0, input: 0, output: 0, last: item.time,
      };
      mEntry.requests += 1;
      mEntry.input += item.input || 0;
      mEntry.output += item.output || 0;
      if (new Date(item.time) > new Date(mEntry.last)) mEntry.last = item.time;
      byModel.set(mName, mEntry);
    }

    if (provWrap) {
      const rows = Array.from(byProvider.values()).sort((a, b) => b[providerMetric] - a[providerMetric]).slice(0, 6);
      if (!rows.length) {
        provWrap.innerHTML = '<div class="h-100 d-grid place-items-center text-muted small">Chưa có dữ liệu.</div>';
      } else {
        const w = Math.max(260, Math.round(provWrap.clientWidth || 440));
        const h = Math.max(170, Math.round(provWrap.clientHeight || 200));
        const maxVal = Math.max(1, ...rows.map(r => r[providerMetric]));
        const step = Math.max(1, Math.ceil(maxVal / 4));
        const top = step * 4;
        const padL = Math.max(34, Math.min(50, 16 + formatCompactNumber(top).length * 7));
        const padR = 12, padT = 12, padB = 28;
        const plotW = w - padL - padR, plotH = h - padT - padB;
        const slot = plotW / rows.length;
        const barW = Math.min(68, Math.max(14, slot * 0.56));
        const maxChars = Math.max(6, Math.floor(slot / 7));
        const yLines = [0, 1, 2, 3, 4].map(i => {
          const y = padT + plotH - (i / 4) * plotH;
          return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${w - padR}" y2="${y.toFixed(1)}" stroke="#f1f5f9" stroke-width="1"/>
            <text x="${padL - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" fill="#94a3b8" font-size="10">${formatCompactNumber(i * step)}</text>`;
        }).join('');
        const barsSvg = rows.map((r, i) => {
          const v = r[providerMetric];
          const bh = Math.max(2, (v / top) * plotH);
          const x = padL + i * slot + (slot - barW) / 2;
          const y = padT + plotH - bh;
          const color = BAR_COLORS[i % BAR_COLORS.length];
          const label = r.name.length > maxChars ? r.name.slice(0, maxChars - 1) + '…' : r.name;
          return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${bh.toFixed(1)}" rx="5" fill="${color}"><title>${escapeSvg(r.name)}: ${new Intl.NumberFormat('vi-VN').format(v)}</title></rect>
            <text x="${(x + barW / 2).toFixed(1)}" y="${h - 8}" text-anchor="middle" fill="#64748b" font-size="10.5">${escapeSvg(label)}</text>`;
        }).join('');
        provWrap.innerHTML = `<svg viewBox="0 0 ${w} ${h}">${yLines}${barsSvg}</svg>`;
      }
    }

    if (modelWrap) {
      const rows = Array.from(byModel.values())
        .map(m => ({name: m.model, tokens: m.input + m.output, requests: m.requests}))
        .sort((a, b) => b[modelMetric] - a[modelMetric])
        .slice(0, 5);
      if (!rows.length) {
        modelWrap.innerHTML = '<div class="h-100 d-grid place-items-center text-muted small">Chưa có dữ liệu.</div>';
      } else {
        const w = Math.max(260, Math.round(modelWrap.clientWidth || 440));
        const h = Math.max(170, Math.round(modelWrap.clientHeight || 200));
        const padL = Math.min(148, Math.max(88, Math.round(w * 0.36)));
        const padR = 16, padT = 10, padB = 24;
        const plotW = w - padL - padR, plotH = h - padT - padB;
        const maxVal = Math.max(1, ...rows.map(r => r[modelMetric]));
        const step = Math.max(1, Math.ceil(maxVal / 4));
        const top = step * 4;
        const rowH = plotH / rows.length;
        const barH = Math.min(22, rowH * 0.62);
        const maxChars = Math.max(10, Math.floor((padL - 12) / 6.2));
        const xLines = [0, 1, 2, 3, 4].map(i => {
          const x = padL + (i / 4) * plotW;
          return `<line x1="${x.toFixed(1)}" y1="${padT}" x2="${x.toFixed(1)}" y2="${padT + plotH}" stroke="#f1f5f9" stroke-width="1"/>
            <text x="${x.toFixed(1)}" y="${h - 6}" text-anchor="middle" fill="#94a3b8" font-size="10">${formatCompactNumber(i * step)}</text>`;
        }).join('');
        const barsSvg = rows.map((r, i) => {
          const v = r[modelMetric];
          const bw = Math.max(3, (v / top) * plotW);
          const y = padT + i * rowH + (rowH - barH) / 2;
          const color = BAR_COLORS[i % BAR_COLORS.length];
          const label = r.name.length > maxChars ? r.name.slice(0, maxChars - 1) + '…' : r.name;
          return `<text x="${padL - 8}" y="${(y + barH / 2 + 3.5).toFixed(1)}" text-anchor="end" fill="#475569" font-size="10.5">${escapeSvg(label)}</text>
            <rect x="${padL}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${barH.toFixed(1)}" rx="4" fill="${color}"><title>${escapeSvg(r.name)}: ${new Intl.NumberFormat('vi-VN').format(v)}</title></rect>`;
        }).join('');
        modelWrap.innerHTML = `<svg viewBox="0 0 ${w} ${h}">${xLines}${barsSvg}</svg>`;
      }
    }

    if (tableBody) {
      tableBody.replaceChildren();
      const rows = Array.from(byModel.values()).sort((a, b) => b.requests - a.requests);
      if (!rows.length) {
        const tr = tableBody.insertRow();
        const td = tr.insertCell();
        td.colSpan = 7;
        td.className = 'text-center text-muted py-3';
        td.textContent = 'Chưa có dữ liệu sử dụng model.';
      } else {
        for (const m of rows) {
          const tr = tableBody.insertRow();
          const c1 = tr.insertCell();
          c1.className = 'fw-semibold font-monospace';
          c1.textContent = m.model;
          const c2 = tr.insertCell();
          c2.className = 'text-muted';
          c2.textContent = m.provider;
          const c3 = tr.insertCell();
          c3.className = 'text-end';
          c3.textContent = m.requests;
          const c4 = tr.insertCell();
          c4.className = 'text-end text-muted';
          c4.textContent = formatRelativeTime(m.last);
          const c5 = tr.insertCell();
          c5.className = 'text-end text-danger';
          c5.textContent = new Intl.NumberFormat('vi-VN').format(m.input);
          const c6 = tr.insertCell();
          c6.className = 'text-end text-success';
          c6.textContent = new Intl.NumberFormat('vi-VN').format(m.output);
          const c7 = tr.insertCell();
          c7.className = 'text-end fw-bold';
          c7.textContent = new Intl.NumberFormat('vi-VN').format(m.input + m.output);
        }
      }
    }
  }

  function drawFlowLines(bars) {
    const svg = analytics.querySelector('[data-flow-svg]');
    const hub = analytics.querySelector('.usage-router-hub');
    if (!svg || !hub) return;
    const nodes = Array.from(bars.querySelectorAll('.usage-provider-node'));
    if (!nodes.length) { svg.innerHTML = ''; return; }
    const svgRect = svg.getBoundingClientRect();
    const hubRect = hub.getBoundingClientRect();
    const width = svg.clientWidth;
    const height = svg.clientHeight;
    if (!width || !height || !svgRect.width) return;
    const scale = svgRect.width / width;
    const endX = (hubRect.left + hubRect.width / 2 - svgRect.left) / scale;
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.innerHTML = nodes.map(node => {
      const r = node.getBoundingClientRect();
      const startX = (r.left + r.width / 2 - svgRect.left) / scale;
      const startY = (r.bottom - svgRect.top) / scale;
      const bendY = (startY + height) / 2;
      const active = node.classList.contains('is-active');
      const path = `M${startX},${startY} C${startX},${bendY} ${endX},${bendY} ${endX},${height}`;
      const line = `<path class="usage-flow-route${active ? ' is-active' : ''}" d="${path}"/>`;
      return active ? line + `<path class="usage-flow-motion" d="${path}"/>` : line;
    }).join('');
  }

  function renderUsage(usage) {
    for (const metric of analytics.querySelectorAll('[data-metric]')) {
      const val = usage[metric.dataset.metric] ?? 0;
      metric.textContent = new Intl.NumberFormat('vi-VN').format(val);
    }
    const bars = analytics.querySelector('[data-usage-bars]');
    const table = analytics.querySelector('[data-usage-rows]');
    const detailTable = analytics.querySelector('[data-usage-detail-rows]');
    bars.replaceChildren();
    table.replaceChildren();
    if (detailTable) detailTable.replaceChildren();

    const metaMap = usage.provider_meta || latestUsage?.provider_meta || {};
    const activeCounts = new Map(usage.providers || []);
    const mergedProviders = new Map();
    for (const conn of choices) {
      const meta = metaMap[conn.provider] || {};
      const label = conn.provider_name || meta.name || conn.provider;
      if (!mergedProviders.has(label)) {
        mergedProviders.set(label, {
          id: conn.provider,
          label,
          icon: conn.provider_icon || meta.icon || '',
          count: activeCounts.get(label) || 0,
        });
      }
    }
    for (const [name, count] of usage.providers || []) {
      const meta = metaMap[name] || {};
      if (!mergedProviders.has(name)) {
        mergedProviders.set(name, {
          id: meta.id || '',
          label: meta.name || name,
          icon: meta.icon || '',
          count,
        });
      } else {
        mergedProviders.get(name).count = count;
      }
    }

    if (!mergedProviders.size) {
      const emptyNode = document.createElement('span');
      emptyNode.className = 'text-muted small';
      emptyNode.textContent = 'Chưa có nhà cung cấp nào.';
      bars.append(emptyNode);
    } else {
      for (const info of mergedProviders.values()) {
        const node = document.createElement('div');
        node.className = 'usage-provider-node' + (info.count > 0 ? ' is-active' : '');
        if (info.icon) {
          const img = document.createElement('img');
          img.src = info.icon;
          img.alt = '';
          img.onerror = () => { img.remove(); };
          node.append(img);
        } else {
          const fallback = document.createElement('i');
          fallback.className = 'fa-solid fa-server text-primary';
          fallback.setAttribute('aria-hidden', 'true');
          node.append(fallback);
        }
        const label = document.createElement('span');
        label.className = 'usage-provider-name';
        label.textContent = info.label;
        label.title = info.label;
        node.append(label);
        if (info.count > 0) {
          const count = document.createElement('span');
          count.className = 'usage-provider-count';
          count.textContent = `${info.count} lượt`;
          node.append(count);
        }
        bars.append(node);
      }
    }
    requestAnimationFrame(() => drawFlowLines(bars));

    if (!usage.requests) {
      const row = table.insertRow();
      const cell = row.insertCell();
      cell.colSpan = 3;
      cell.className = 'text-muted text-center py-3';
      cell.textContent = 'Chưa có yêu cầu.';
      renderChart([]);
      renderSubCharts([]);
      return;
    }

    const formatter = new Intl.DateTimeFormat('vi-VN', {dateStyle: 'short', timeStyle: 'short'});
    for (const item of usage.recent) {
      const row = table.insertRow();
      const modelCell = row.insertCell();
      const modelWrap = document.createElement('div');
      modelWrap.className = 'usage-recent-model';
      const dot = document.createElement('span');
      dot.className = 'usage-dot ' + (item.success ? 'ok' : 'err');
      const code = document.createElement('span');
      code.className = 'usage-recent-model-name font-monospace';
      code.title = item.model;
      code.textContent = item.model;
      modelWrap.append(dot, code);
      modelCell.append(modelWrap);

      const ioCell = row.insertCell();
      ioCell.className = 'text-end text-nowrap';
      ioCell.innerHTML = `<span class="text-danger">${item.input ?? '–'}↑</span> <span class="text-success">${item.output ?? '–'}↓</span>`;

      const whenCell = row.insertCell();
      whenCell.className = 'text-end text-muted text-nowrap';
      whenCell.textContent = formatRelativeTime(item.time);

      if (detailTable) {
        const dRow = detailTable.insertRow();
        dRow.insertCell().textContent = item.provider;
        dRow.insertCell().textContent = item.model;
        dRow.insertCell().textContent = `${item.input ?? '–'} / ${item.output ?? '–'}`;
        dRow.insertCell().textContent = item.ms != null ? `${item.ms} ms` : '–';
        dRow.insertCell().textContent = item.success ? 'Thành công' : 'Lỗi';
        dRow.insertCell().textContent = formatter.format(new Date(item.time));
      }
    }
    renderChart(usage.recent);
    renderSubCharts(usage.recent);
  }

  function formatInlineMarkdown(escapedText) {
    const codeSlots = [];
    let out = escapedText.replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = codeSlots.length;
      codeSlots.push(`<code class="pg-md-code">${code}</code>`);
      return `\u0000CODE${idx}\u0000`;
    });
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) =>
      `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`
    );
    out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    out = out.replace(/__([^_]+)__/g, '<strong>$1</strong>');
    out = out.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, '$1<em>$2</em>');
    return out.replace(/\u0000CODE(\d+)\u0000/g, (_, idx) => codeSlots[Number(idx)] || '');
  }

  function renderChatMarkdown(rawText) {
    const source = String(rawText || '').replace(/\r\n?/g, '\n').trim();
    if (!source) return '';
    const blockSlots = [];
    const withPlaceholders = source.replace(/```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = blockSlots.length;
      const langBadge = lang ? `<div class="pg-md-lang">${escapeSvg(lang)}</div>` : '';
      blockSlots.push(`<pre class="pg-md-pre">${langBadge}<code>${escapeSvg(code.replace(/\n$/, ''))}</code></pre>`);
      return `\n\u0000BLOCK${idx}\u0000\n`;
    });

    const lines = escapeSvg(withPlaceholders).split('\n');
    const html = [];
    let i = 0;

    const isTableSep = line => /^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(line);
    const splitCells = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();
      if (!trimmed) { i++; continue; }

      const blockMatch = trimmed.match(/^\u0000BLOCK(\d+)\u0000$/);
      if (blockMatch) {
        html.push(blockSlots[Number(blockMatch[1])] || '');
        i++;
        continue;
      }

      if (/^#{1,4}\s+/.test(trimmed)) {
        const text = trimmed.replace(/^#{1,4}\s+/, '');
        html.push(`<h4 class="pg-md-h">${formatInlineMarkdown(text)}</h4>`);
        i++;
        continue;
      }

      if (/^[-*_]{3,}$/.test(trimmed)) {
        html.push('<hr class="pg-md-hr">');
        i++;
        continue;
      }

      if (trimmed.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const headers = splitCells(trimmed);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().includes('|') && lines[i].trim() !== '') {
          rows.push(splitCells(lines[i]));
          i++;
        }
        const ths = headers.map(h => `<th>${formatInlineMarkdown(h)}</th>`).join('');
        const trs = rows.map(r => `<tr>${headers.map((_, idx) => `<td>${formatInlineMarkdown(r[idx] ?? '')}</td>`).join('')}</tr>`).join('');
        html.push(`<div class="pg-md-table-wrap"><table class="pg-md-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table></div>`);
        continue;
      }

      if (/^&gt;\s?/.test(trimmed)) {
        const quoteLines = [];
        while (i < lines.length && /^&gt;\s?/.test(lines[i].trim())) {
          quoteLines.push(formatInlineMarkdown(lines[i].trim().replace(/^&gt;\s?/, '')));
          i++;
        }
        html.push(`<blockquote class="pg-md-quote">${quoteLines.join('<br>')}</blockquote>`);
        continue;
      }

      if (/^[-*+]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(`<li>${formatInlineMarkdown(lines[i].replace(/^\s*[-*+]\s+/, ''))}</li>`);
          i++;
        }
        html.push(`<ul class="pg-md-list">${items.join('')}</ul>`);
        continue;
      }

      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(`<li>${formatInlineMarkdown(lines[i].replace(/^\s*\d+\.\s+/, ''))}</li>`);
          i++;
        }
        html.push(`<ol class="pg-md-list">${items.join('')}</ol>`);
        continue;
      }

      const para = [];
      while (i < lines.length) {
        const cur = lines[i].trim();
        if (!cur || /^\u0000BLOCK\d+\u0000$/.test(cur) || /^#{1,4}\s+/.test(cur) || /^[-*_]{3,}$/.test(cur) ||
            /^&gt;\s?/.test(cur) || /^[-*+]\s+/.test(cur) || /^\d+\.\s+/.test(cur) ||
            (cur.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1]))) {
          break;
        }
        para.push(formatInlineMarkdown(cur));
        i++;
      }
      if (para.length) html.push(`<p>${para.join('<br>')}</p>`);
    }
    return html.join('');
  }

  function appendMessage(role, text, modelLabel, files) {
    const row = document.createElement('div');
    row.className = 'playground-msg-row ' + (role === 'user' ? 'is-user' : 'is-assistant');

    const avatar = document.createElement('div');
    avatar.className = 'playground-avatar';
    avatar.innerHTML = role === 'user'
      ? '<i class="fa-solid fa-user"></i>'
      : '<i class="fa-solid fa-robot"></i>';

    const bubble = document.createElement('article');
    bubble.className = 'playground-bubble';

    if (role === 'assistant') {
      const head = document.createElement('div');
      head.className = 'playground-bubble-head';
      const label = document.createElement('strong');
      label.textContent = modelLabel || model.value || 'AI';
      head.append(label);

      const copyBtn = document.createElement('button');
      copyBtn.type = 'button';
      copyBtn.className = 'playground-copy-btn';
      copyBtn.title = 'Sao chép';
      copyBtn.innerHTML = '<i class="fa-regular fa-copy"></i>';
      copyBtn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(text);
          copyBtn.innerHTML = '<i class="fa-solid fa-check text-success"></i>';
          setTimeout(() => { copyBtn.innerHTML = '<i class="fa-regular fa-copy"></i>'; }, 1500);
        } catch {}
      });
      head.append(copyBtn);
      bubble.append(head);
    }

    if (Array.isArray(files) && files.length) {
      const filesWrap = document.createElement('div');
      filesWrap.className = 'chatbot-msg-files';
      for (const f of files) {
        if ((f.mime || '').startsWith('image/') && f.data_b64) {
          const thumb = document.createElement('div');
          thumb.className = 'chatbot-msg-img-card';
          const img = document.createElement('img');
          img.src = f.data_b64;
          img.alt = f.name || 'image';
          const cap = document.createElement('span');
          cap.textContent = f.name || 'image';
          cap.title = f.name || '';
          thumb.append(img, cap);
          filesWrap.append(thumb);
        } else {
          const tag = document.createElement('span');
          tag.className = 'chatbot-msg-file-tag';
          tag.title = f.name || '';
          tag.innerHTML = `<i class="fa-regular fa-file-lines" aria-hidden="true"></i><span>${escapeSvg(f.name)}</span>`;
          filesWrap.append(tag);
        }
      }
      bubble.append(filesWrap);
    }

    if (role === 'assistant') {
      const content = document.createElement('div');
      content.className = 'playground-md';
      content.innerHTML = renderChatMarkdown(text);
      bubble.append(content);
    } else {
      const content = document.createElement('p');
      content.className = 'playground-user-text';
      content.textContent = text;
      bubble.append(content);
    }
    row.append(avatar, bubble);
    thread.append(row);
    thread.scrollTop = thread.scrollHeight;
    return row;
  }

  function appendTypingIndicator() {
    const row = document.createElement('div');
    row.className = 'playground-msg-row is-assistant is-typing';
    row.innerHTML = `
      <div class="playground-avatar"><i class="fa-solid fa-robot"></i></div>
      <article class="playground-bubble">
        <div class="playground-bubble-head"><strong>${escapeSvg(model.value || 'AI')}</strong></div>
        <div class="playground-typing-dots" aria-label="Đang trả lời"><span></span><span></span><span></span></div>
      </article>
    `;
    thread.append(row);
    thread.scrollTop = thread.scrollHeight;
    return row;
  }

  function populateModels() {
    const selected = choices.find(item => item.id === connection.value);
    model.replaceChildren(new Option('Chọn model', ''));
    if (selected) {
      for (const name of selected.models) {
        model.add(new Option(name, name, false, name === selected.default_model));
      }
      if (!model.value && selected.models.length > 0) model.selectedIndex = 1;
    }
    renderModelMenu();
  }

  function renderModelMenu() {
    if (!modelMenuList) return;
    modelMenuList.replaceChildren();
    if (!choices.length) {
      const empty = document.createElement('div');
      empty.className = 'chatbot-history-empty';
      empty.textContent = 'Chưa có kết nối AI đang bật.';
      modelMenuList.append(empty);
      return;
    }
    for (const conn of choices) {
      const group = document.createElement('div');
      group.className = 'chatbot-model-group-label';
      group.textContent = `${conn.name} · ${conn.provider}`;
      modelMenuList.append(group);

      for (const mName of conn.models) {
        const opt = document.createElement('button');
        opt.type = 'button';
        const active = conn.id === connection.value && mName === model.value;
        const readsImage = conn.image_models?.includes(mName);
        if (readsImage) opt.setAttribute('aria-label', `${mName} · Đọc ảnh`);
        opt.className = 'chatbot-model-option' + (active ? ' is-active' : '');
        opt.innerHTML = `<i class="fa-${readsImage ? 'regular fa-image' : 'solid fa-wand-magic-sparkles'} opacity-75" ${readsImage ? 'title="Đọc ảnh"' : ''} aria-hidden="true"></i>
          <span class="chatbot-model-option-name font-monospace" title="${escapeSvg(mName)}">${escapeSvg(mName)}</span>
          ${active ? '<i class="fa-solid fa-check text-primary" aria-hidden="true"></i>' : ''}`;
        opt.addEventListener('click', () => {
          connection.value = conn.id;
          populateModels();
          model.value = mName;
          renderModelMenu();
          refreshControls();
          if (modelMenu) modelMenu.hidden = true;
          pickerBtn?.setAttribute('aria-expanded', 'false');
          message.focus();
        });
        modelMenuList.append(opt);
      }
    }
  }

  async function persistSessions() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(sessions.slice(0, 25))); } catch {}
    try {
      await fetch(window.location.pathname, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': chat.dataset.csrf},
        body: JSON.stringify({history_action: 'save', sessions: sessions.slice(0, 25)})
      });
    } catch {}
  }

  function renderHistoryList() {
    if (!historyList) return;
    historyList.replaceChildren();
    if (!sessions.length) {
      const empty = document.createElement('div');
      empty.className = 'chatbot-history-empty';
      empty.textContent = 'Chưa có lịch sử trò chuyện nào.';
      historyList.append(empty);
      refreshControls();
      return;
    }
    for (const s of sessions) {
      const item = document.createElement('div');
      item.className = 'chatbot-history-item' + (s.id === activeSessionId ? ' is-active' : '');
      const meta = document.createElement('div');
      meta.className = 'chatbot-history-item-meta';
      const title = document.createElement('span');
      title.className = 'chatbot-history-item-title';
      title.textContent = s.title || 'Cuộc trò chuyện';
      const sub = document.createElement('span');
      sub.className = 'chatbot-history-item-sub';
      sub.textContent = `${s.model || 'AI'} · ${s.messages?.length || 0} tin nhắn · ${s.updated_at ? formatRelativeTime(s.updated_at) : 'Mới'}`;
      meta.append(title, sub);

      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'chatbot-history-del';
      del.title = 'Xóa cuộc chat';
      del.innerHTML = '<i class="fa-solid fa-xmark" aria-hidden="true"></i>';
      del.addEventListener('click', e => {
        e.stopPropagation();
        sessions = sessions.filter(x => x.id !== s.id);
        if (activeSessionId === s.id) {
          startNewChat();
        } else {
          renderHistoryList();
        }
        persistSessions();
      });

      item.append(meta, del);
      item.addEventListener('click', () => {
        loadSession(s.id);
        if (historyDrawer) historyDrawer.hidden = true;
        historyToggle?.setAttribute('aria-expanded', 'false');
      });
      historyList.append(item);
    }
    refreshControls();
  }

  function loadSession(sid) {
    const sess = sessions.find(s => s.id === sid);
    if (!sess) return;
    activeSessionId = sess.id;
    if (sess.connection_id && choices.some(c => c.id === sess.connection_id)) {
      connection.value = sess.connection_id;
      populateModels();
      if (sess.model && Array.from(model.options).some(o => o.value === sess.model)) {
        model.value = sess.model;
      }
      renderModelMenu();
    }
    history.length = 0;
    thread.replaceChildren();
    for (const msg of (sess.messages || [])) {
      appendMessage(msg.role, msg.text, sess.model);
      history.push({role: msg.role, text: msg.text});
    }
    if (!history.length) {
      thread.replaceChildren(...initialThread.map(node => node.cloneNode(true)));
    }
    status.textContent = '';
    renderHistoryList();
    refreshControls();
  }

  function startNewChat() {
    activeSessionId = '';
    history.length = 0;
    thread.replaceChildren(...initialThread.map(node => node.cloneNode(true)));
    status.textContent = '';
    renderHistoryList();
    refreshControls();
  }

  function syncActiveSession() {
    if (!history.length) return;
    const firstUser = history.find(m => m.role === 'user')?.text || 'Cuộc trò chuyện';
    const title = firstUser.replace(/\s+/g, ' ').trim().slice(0, 60);
    if (!activeSessionId) {
      activeSessionId = 'c_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6);
    }
    const existingIdx = sessions.findIndex(s => s.id === activeSessionId);
    const record = {
      id: activeSessionId,
      title,
      connection_id: connection.value,
      model: model.value,
      updated_at: new Date().toISOString(),
      messages: history.slice(-40),
    };
    if (existingIdx >= 0) sessions.splice(existingIdx, 1);
    sessions.unshift(record);
    if (sessions.length > 25) sessions.length = 25;
    renderHistoryList();
    persistSessions();
  }

  connection.addEventListener('change', () => {
    populateModels();
    refreshControls();
  });
  model.addEventListener('change', () => { renderModelMenu(); refreshControls(); });
  message.addEventListener('input', () => {
    message.style.height = 'auto';
    message.style.height = Math.min(message.scrollHeight, 140) + 'px';
    refreshControls();
  });
  clearBtns.forEach(btn => btn.addEventListener('click', () => {
    startNewChat();
    if (historyDrawer) historyDrawer.hidden = true;
    historyToggle?.setAttribute('aria-expanded', 'false');
    message.focus();
  }));
  historyToggle?.addEventListener('click', () => {
    if (!historyDrawer) return;
    const nextHidden = !historyDrawer.hidden;
    historyDrawer.hidden = nextHidden;
    historyToggle.setAttribute('aria-expanded', nextHidden ? 'false' : 'true');
    if (!nextHidden) renderHistoryList();
  });
  pickerBtn?.addEventListener('click', e => {
    e.stopPropagation();
    if (!modelMenu) return;
    const willOpen = modelMenu.hidden;
    modelMenu.hidden = !willOpen;
    pickerBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
  });
  document.addEventListener('click', e => {
    if (modelMenu && !modelMenu.hidden && !e.target.closest('.chatbot-model-picker-wrap')) {
      modelMenu.hidden = true;
      pickerBtn?.setAttribute('aria-expanded', 'false');
    }
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && modelMenu && !modelMenu.hidden) {
      modelMenu.hidden = true;
      pickerBtn?.setAttribute('aria-expanded', 'false');
    }
  });
  scrollUsageLink?.addEventListener('click', () => {
    if (modelMenu) modelMenu.hidden = true;
    pickerBtn?.setAttribute('aria-expanded', 'false');
  });
  function renderAttachments() {
    if (!attachmentsBar) return;
    attachmentsBar.replaceChildren();
    attachmentsBar.hidden = pendingFiles.length === 0;
    pendingFiles.forEach((f, idx) => {
      const chip = document.createElement('div');
      chip.className = 'chatbot-att-chip';
      const icon = (f.mime || '').startsWith('image/') ? 'fa-regular fa-image text-primary' : 'fa-regular fa-file-lines text-muted';
      chip.innerHTML = `<i class="${icon}" aria-hidden="true"></i><span title="${escapeSvg(f.name)}">${escapeSvg(f.name)}</span>`;
      const rm = document.createElement('button');
      rm.type = 'button';
      rm.title = 'Gỡ tệp';
      rm.innerHTML = '<i class="fa-solid fa-xmark" aria-hidden="true"></i>';
      rm.addEventListener('click', () => {
        pendingFiles.splice(idx, 1);
        renderAttachments();
        refreshControls();
      });
      chip.append(rm);
      attachmentsBar.append(chip);
    });
  }

  async function addAttachedFiles(fileList) {
    for (const file of Array.from(fileList || [])) {
      if (pendingFiles.length >= 5) {
        status.textContent = 'Tối đa 5 tệp mỗi lượt.';
        break;
      }
      if (file.size > 15 * 1024 * 1024) {
        status.textContent = `${file.name} vượt quá 15MB.`;
        continue;
      }
      const isText = (file.type || '').startsWith('text/') || /\.(txt|csv|json|md|log|py|ts|js|html|xml)$/i.test(file.name);
      const item = { name: file.name, mime: file.type || 'application/octet-stream', data_b64: '', text_excerpt: '' };
      if (isText) {
        try {
          const txt = await file.text();
          item.text_excerpt = txt.slice(0, 8000);
        } catch {}
      } else {
        item.data_b64 = await new Promise(res => {
          const r = new FileReader();
          r.onload = () => res(typeof r.result === 'string' ? r.result : '');
          r.onerror = () => res('');
          r.readAsDataURL(file);
        });
      }
      pendingFiles.push(item);
    }
    renderAttachments();
    refreshControls();
  }

  attachBtn?.addEventListener('click', () => fileInput?.click());
  fileInput?.addEventListener('change', async () => {
    if (fileInput.files?.length) {
      await addAttachedFiles(fileInput.files);
      fileInput.value = '';
      message.focus();
    }
  });
  message.addEventListener('paste', async event => {
    const files = event.clipboardData?.files;
    if (files?.length) {
      await addAttachedFiles(files);
    }
  });
  message.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!send.disabled) form.requestSubmit();
    }
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (send.disabled) return;
    const filesCopy = pendingFiles.splice(0, pendingFiles.length);
    renderAttachments();
    const rawText = message.value.trim();
    const text = rawText || `Hãy xem ${filesCopy.map(f => f.name).join(', ')} và hỗ trợ tôi.`;
    chat.querySelector('.playground-empty')?.remove();
    const userBubble = appendMessage('user', text, null, filesCopy);
    const typingRow = appendTypingIndicator();
    const turn = {role: 'user', text};
    busy = true;
    message.value = '';
    message.style.height = 'auto';
    refreshControls();
    status.textContent = 'Đang trả lời…';
    try {
      const tail = [...history, turn].slice(-24);
      while (tail.length > 1 && tail.reduce((total, item) => total + item.text.length, 0) > 24000) tail.shift();
      const response = await fetch(window.location.pathname, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': chat.dataset.csrf},
        body: JSON.stringify({connection_id: connection.value, model: model.value, messages: tail, attachments: filesCopy})
      });
      const data = await response.json();
      if (data.usage) {
        latestUsage = data.usage;
        if (analytics) renderUsage(filterByRange(latestUsage, activeRange));
      }
      if (!response.ok) throw new Error(data.error || 'Yêu cầu thất bại.');
      typingRow.remove();
      appendMessage('assistant', data.reply);
      const historyNote = filesCopy.length ? `${text} [${filesCopy.map(f => f.name).join(', ')}]` : text;
      history.push({role: 'user', text: historyNote}, {role: 'assistant', text: data.reply.slice(0, 6000)});
      if (history.length > 40) history.splice(0, history.length - 40);
      syncActiveSession();
      status.textContent = '';
    } catch (error) {
      typingRow.remove();
      userBubble.remove();
      pendingFiles.push(...filesCopy);
      renderAttachments();
      if (!message.value) message.value = rawText;
      status.textContent = error.message;
    } finally {
      busy = false;
      refreshControls();
    }
  });

  analytics?.querySelectorAll('[data-usage-tab]').forEach(tab => {
    tab.addEventListener('click', () => {
      const target = tab.dataset.usageTab;
      analytics.querySelectorAll('[data-usage-tab]').forEach(btn => {
        const active = btn === tab;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      analytics.querySelectorAll('[data-usage-panel]').forEach(panel => {
        panel.hidden = panel.dataset.usagePanel !== target;
      });
      if (target === 'overview') {
        requestAnimationFrame(() => {
          const filtered = filterByRange(latestUsage, activeRange);
          renderChart(filtered.recent);
          renderSubCharts(filtered.recent);
          const bars = analytics.querySelector('[data-usage-bars]');
          if (bars) drawFlowLines(bars);
        });
      }
    });
  });

  let latestUsage = analytics ? JSON.parse(analytics.querySelector('[data-playground-usage]')?.textContent || 'null') : null;
  let activeRange = 'today';

  function filterByRange(usage, range) {
    if (!usage || !Array.isArray(usage.recent) || range === 'all') return usage;
    const now = Date.now();
    const startOfToday = new Date();
    startOfToday.setHours(0, 0, 0, 0);
    const cutoff = {
      today: startOfToday.getTime(),
      '24h': now - 24 * 3600 * 1000,
      '7d': now - 7 * 24 * 3600 * 1000,
      '30d': now - 30 * 24 * 3600 * 1000,
    }[range] ?? 0;
    const filtered = usage.recent.filter(item => new Date(item.time).getTime() >= cutoff);
    const providers = {};
    for (const item of filtered) providers[item.provider] = (providers[item.provider] || 0) + 1;
    return {
      requests: filtered.length,
      input: filtered.reduce((s, r) => s + (r.input || 0), 0),
      cached: filtered.reduce((s, r) => s + (r.cached || 0), 0),
      output: filtered.reduce((s, r) => s + (r.output || 0), 0),
      errors: filtered.filter(r => !r.success).length,
      providers: Object.entries(providers).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])),
      provider_meta: usage.provider_meta || {},
      recent: filtered,
    };
  }

  analytics?.querySelectorAll('[data-usage-range]').forEach(btn => {
    btn.addEventListener('click', () => {
      activeRange = btn.dataset.usageRange;
      analytics.querySelectorAll('[data-usage-range]').forEach(el => el.classList.toggle('active', el === btn));
      renderUsage(filterByRange(latestUsage, activeRange));
    });
  });

  analytics?.querySelectorAll('[data-chart-mode]').forEach(btn => {
    btn.addEventListener('click', () => {
      chartMode = btn.dataset.chartMode;
      analytics.querySelectorAll('[data-chart-mode]').forEach(el => el.classList.toggle('active', el === btn));
      renderChart(filterByRange(latestUsage, activeRange).recent);
    });
  });

  analytics?.querySelectorAll('[data-provider-metric]').forEach(btn => {
    btn.addEventListener('click', () => {
      providerMetric = btn.dataset.providerMetric;
      analytics.querySelectorAll('[data-provider-metric]').forEach(el => el.classList.toggle('active', el === btn));
      renderSubCharts(filterByRange(latestUsage, activeRange).recent);
    });
  });

  analytics?.querySelectorAll('[data-model-metric]').forEach(btn => {
    btn.addEventListener('click', () => {
      modelMetric = btn.dataset.modelMetric;
      analytics.querySelectorAll('[data-model-metric]').forEach(el => el.classList.toggle('active', el === btn));
      renderSubCharts(filterByRange(latestUsage, activeRange).recent);
    });
  });

  let flowScale = 1;
  const flowStage = analytics?.querySelector('[data-flow-stage]');
  analytics?.querySelectorAll('[data-flow-zoom]').forEach(btn => {
    btn.addEventListener('click', () => {
      const action = btn.dataset.flowZoom;
      flowScale = action === 'in' ? Math.min(1.4, flowScale + 0.15) : action === 'out' ? Math.max(0.7, flowScale - 0.15) : 1;
      if (flowStage) flowStage.style.transform = `scale(${flowScale})`;
      const bars = analytics.querySelector('[data-usage-bars]');
      if (bars) requestAnimationFrame(() => drawFlowLines(bars));
    });
  });

  if (analytics && typeof ResizeObserver !== 'undefined') {
    let resizeRaf = 0;
    const ro = new ResizeObserver(() => {
      const overviewPanel = analytics.querySelector('[data-usage-panel="overview"]');
      if (overviewPanel?.hidden) return;
      cancelAnimationFrame(resizeRaf);
      resizeRaf = requestAnimationFrame(() => {
        const filtered = filterByRange(latestUsage, activeRange);
        renderChart(filtered.recent);
        renderSubCharts(filtered.recent);
        const bars = analytics.querySelector('[data-usage-bars]');
        if (bars) drawFlowLines(bars);
      });
    });
    ro.observe(analytics);
  }

  if (choices.length > 0 && !connection.value) {
    connection.value = choices[0].id;
    populateModels();
  }
  if (activeSessionId) {
    loadSession(activeSessionId);
  } else {
    renderHistoryList();
  }
  if (analytics && latestUsage) renderUsage(filterByRange(latestUsage, activeRange));
  refreshControls();
})();
