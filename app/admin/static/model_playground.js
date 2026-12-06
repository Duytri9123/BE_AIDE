(() => {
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
  const clear = chat.querySelector('[data-clear-chat]');
  const modelPill = chat.querySelector('[data-active-model-pill] span');
  const history = [];
  let busy = false;

  function refreshControls() {
    send.disabled = busy || !connection.value || !model.value || !message.value.trim();
    connection.disabled = busy;
    model.disabled = busy || !connection.value;
    clear.disabled = busy;
    if (modelPill) {
      modelPill.textContent = model.value ? model.value : 'Chưa chọn model';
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

    if (!usage.requests) {
      const emptyNode = document.createElement('span');
      emptyNode.className = 'text-muted small';
      emptyNode.textContent = 'Chưa có lượt gọi nào.';
      bars.append(emptyNode);
      const row = table.insertRow();
      const cell = row.insertCell();
      cell.colSpan = 3;
      cell.className = 'text-muted text-center py-3';
      cell.textContent = 'Chưa có yêu cầu.';
      return;
    }

    for (const [name, count] of usage.providers) {
      const node = document.createElement('div');
      node.className = 'usage-provider-node';
      const label = document.createElement('span');
      label.textContent = name;
      const badge = document.createElement('span');
      badge.className = 'badge bg-light text-dark border';
      badge.textContent = `${count} req`;
      node.append(label, badge);
      bars.append(node);
    }

    const formatter = new Intl.DateTimeFormat('vi-VN', {dateStyle: 'short', timeStyle: 'short'});
    for (const item of usage.recent) {
      const row = table.insertRow();
      const modelCell = row.insertCell();
      const dot = document.createElement('span');
      dot.className = 'usage-dot ' + (item.success ? 'ok' : 'err');
      const code = document.createElement('span');
      code.className = 'font-monospace';
      code.textContent = item.model;
      modelCell.append(dot, code);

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
  }

  function appendMessage(role, text) {
    const row = document.createElement('div');
    row.className = 'playground-msg-row ' + (role === 'user' ? 'is-user' : 'is-assistant');

    const avatar = document.createElement('div');
    avatar.className = 'playground-avatar';
    avatar.innerHTML = role === 'user'
      ? '<i class="fa-solid fa-user"></i>'
      : '<i class="fa-solid fa-robot"></i>';

    const bubble = document.createElement('article');
    bubble.className = 'playground-bubble';

    const head = document.createElement('div');
    head.className = 'playground-bubble-head';
    const label = document.createElement('strong');
    label.textContent = role === 'user' ? 'Bạn' : model.value;
    head.append(label);

    if (role === 'assistant') {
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
    }

    const content = document.createElement('p');
    content.textContent = text;
    bubble.append(head, content);
    row.append(avatar, bubble);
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
  }

  function resetChat() {
    history.length = 0;
    thread.replaceChildren(...initialThread.map(node => node.cloneNode(true)));
    status.textContent = '';
  }

  connection.addEventListener('change', () => {
    populateModels();
    resetChat();
    refreshControls();
  });
  model.addEventListener('change', () => { resetChat(); refreshControls(); });
  message.addEventListener('input', () => {
    message.style.height = 'auto';
    message.style.height = Math.min(message.scrollHeight, 140) + 'px';
    refreshControls();
  });
  clear.addEventListener('click', () => { resetChat(); message.focus(); });
  chat.querySelectorAll('[data-quick-prompt]').forEach(btn => {
    btn.addEventListener('click', () => {
      message.value = btn.dataset.quickPrompt || '';
      message.dispatchEvent(new Event('input'));
      message.focus();
    });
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
    const text = message.value.trim();
    chat.querySelector('.playground-empty')?.remove();
    const userBubble = appendMessage('user', text);
    const turn = {role: 'user', text};
    busy = true;
    message.value = '';
    message.style.height = 'auto';
    refreshControls();
    status.textContent = 'Model đang trả lời…';
    try {
      const tail = [...history, turn].slice(-12);
      while (tail.length > 1 && tail.reduce((total, item) => total + item.text.length, 0) > 24000) tail.shift();
      const response = await fetch(window.location.pathname, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': chat.dataset.csrf},
        body: JSON.stringify({connection_id: connection.value, model: model.value, messages: tail})
      });
      const data = await response.json();
      if (data.usage) {
        latestUsage = data.usage;
        renderUsage(filterByRange(latestUsage, activeRange));
      }
      if (!response.ok) throw new Error(data.error || 'Yêu cầu thất bại.');
      appendMessage('assistant', data.reply);
      history.push(turn, {role: 'assistant', text: data.reply.slice(0, 6000)});
      if (history.length > 12) history.splice(0, history.length - 12);
      status.textContent = '';
    } catch (error) {
      userBubble.remove();
      if (!message.value) message.value = text;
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
    });
  });

  let latestUsage = JSON.parse(analytics.querySelector('[data-playground-usage]').textContent);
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

  if (choices.length > 0 && !connection.value) {
    connection.value = choices[0].id;
    populateModels();
  }
  renderUsage(filterByRange(latestUsage, activeRange));
  refreshControls();
})();
