(() => {
  const panel = document.querySelector('.gemini-page');
  if (!panel) return;
  const thinking = panel.querySelector('[data-provider-thinking]');
  function syncThinkingModelLabels() {
    if (!thinking) return;
    const mode = thinking.value;
    panel.querySelectorAll('[data-model-chip]').forEach(chip => {
      if (chip.dataset.providerApiType !== 'google_gemini') return;
      const base = chip.dataset.modelKey;
      const formatted = mode === 'auto' ? `gemini/${base}` : `gemini/${base}(${mode})`;
      const code = chip.querySelector('[data-model-code]');
      const copyBtn = chip.querySelector('[data-model-copy]');
      if (code) { code.textContent = formatted; code.title = formatted; }
      if (copyBtn) copyBtn.dataset.modelCopy = formatted;
    });
  }
  thinking?.addEventListener('change', syncThinkingModelLabels);
  syncThinkingModelLabels();
  panel.addEventListener('submit', async event => {
    const form = event.target;
    const actionVal = form.elements.action?.value || '';
    if (!actionVal.startsWith('test')) return;
    event.preventDefault();
    const btn = form.querySelector('button[type="submit"]');
    const origHtml = btn ? btn.innerHTML : '';
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i>';
    }
    const fd = new FormData(form);
    if (thinking) fd.set('thinking', thinking.value);
    try {
      const resp = await fetch(window.location.href, {
        method: 'POST',
        headers: {'X-Requested-With': 'fetch'},
        body: fd,
      });
      const data = await resp.json();
      let box = panel.querySelector('[data-check-results]');
      if (!box) {
        box = document.createElement('div');
        box.setAttribute('role', 'status');
        box.setAttribute('data-check-results', '');
        box.className = 'alert alert-light border mb-0';
        const targetBody = panel.querySelector('.gemini-body');
        if (targetBody) targetBody.append(box);
      }
      if (!resp.ok || data.error) {
        box.className = 'alert alert-danger mb-0';
        box.textContent = data.error || 'Kiểm tra thất bại.';
        return;
      }
      box.className = 'alert alert-light border mb-0';
      const rows = data.checks || [];
      box.innerHTML = '<h3 class="h6 mb-2 fw-bold">Kết quả kiểm tra</h3>' + rows.map(c =>
        `<p class="mb-1 small"><strong>${c.name}</strong> · ${c.model || 'Chưa chọn model'} · <span class="${c.ok ? 'text-success' : 'text-danger'} fw-semibold">${c.ok ? 'Thành công' : 'Thất bại'}</span> · ${c.detail}</p>`
      ).join('');
      for (const c of rows) {
        const chip = Array.from(panel.querySelectorAll('[data-model-chip]')).find(el => el.dataset.modelKey === c.model);
        if (chip) {
          chip.classList.toggle('is-failed', !c.ok);
          chip.classList.toggle('is-passed', c.ok);
        }
      }
    } catch {
      // Fallback: ignore network error quietly
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    }
  });

  panel.addEventListener('click', async event => {
    const button = event.target.closest('[data-model-copy]');
    if (!button) return;
    try {
      await navigator.clipboard.writeText(button.dataset.modelCopy);
      button.querySelector('span').textContent = 'Đã sao chép';
    } catch {
      button.querySelector('span').textContent = 'Không sao chép được';
    }
  });

  const dialog = document.getElementById('provider-key-dialog');
  const trigger = document.querySelector('[data-add-provider-key]');
  if (!dialog || !trigger) return;
  const button = dialog.querySelector('[data-verify-key]');
  const input = dialog.querySelector('#provider-key-value');
  const feedback = dialog.querySelector('[data-key-feedback]');
  let pending;
  function resetVerification() {
    pending?.abort();
    feedback.textContent = '';
    if (button) button.disabled = false;
  }
  trigger.addEventListener('click', () => dialog.showModal());
  dialog.querySelectorAll('[data-close-provider-key]').forEach(control => {
    control.addEventListener('click', () => dialog.close());
  });
  dialog.addEventListener('close', () => {
    resetVerification();
    input.value = '';
    trigger.focus();
  });
  input.addEventListener('input', resetVerification);
  if (dialog.hasAttribute('data-open-on-load')) dialog.showModal();
  button?.addEventListener('click', async () => {
    if (!input.reportValidity()) return;
    resetVerification();
    const request = new AbortController();
    pending = request;
    button.disabled = true;
    feedback.textContent = 'Đang xác thực…';
    feedback.classList.remove('text-danger');
    try {
      const response = await fetch('/api/v1/admin-api/verify-provider-key', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({provider_id: dialog.dataset.provider, api_key: input.value.trim()}),
        signal: request.signal
      });
      const data = await response.json();
      if (request.signal.aborted) return;
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Không xác thực được API key.');
      const count = Array.isArray(data.models) ? data.models.length : 0;
      feedback.textContent = count ? `API key hợp lệ (${count} model khả dụng).` : 'API key hợp lệ.';
    } catch (error) {
      if (!request.signal.aborted) {
        feedback.classList.add('text-danger');
        feedback.textContent = error.message;
      }
    } finally {
      if (pending === request) button.disabled = false;
    }
  });

  const nousDialog = document.getElementById('nous-oauth-dialog');
  if (nousDialog) {
    const openBtn = document.querySelector('[data-nous-oauth-open]');
    const startBtn = nousDialog.querySelector('[data-nous-start]');
    const stepStart = nousDialog.querySelector('#nous-oauth-step-start');
    const stepCode = nousDialog.querySelector('#nous-oauth-step-code');
    const codeEl = nousDialog.querySelector('#nous-user-code');
    const copyBtn = nousDialog.querySelector('[data-nous-copy]');
    const linkEl = nousDialog.querySelector('#nous-verify-link');
    const statusEl = nousDialog.querySelector('#nous-oauth-status');
    const nameInput = nousDialog.querySelector('#nous-oauth-name');
    const checkNowBtn = nousDialog.querySelector('[data-nous-check-now]');
    let pollTimer = null;
    let currentDeviceCode = '';
    let currentIntervalSec = 5;
    let isPolling = false;
    let isAuthorized = false;

    function stopPolling() {
      if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
      currentDeviceCode = '';
    }

    openBtn?.addEventListener('click', () => {
      stopPolling();
      isAuthorized = false;
      isPolling = false;
      stepStart.hidden = false;
      stepCode.hidden = true;
      statusEl.textContent = '';
      statusEl.classList.remove('text-danger', 'text-success');
      if (startBtn) startBtn.disabled = false;
      nousDialog.showModal();
    });

    nousDialog.querySelectorAll('[data-close-nous-oauth]').forEach(el => {
      el.addEventListener('click', () => nousDialog.close());
    });
    nousDialog.addEventListener('close', stopPolling);

    copyBtn?.addEventListener('click', async () => {
      if (!codeEl?.textContent) return;
      try { await navigator.clipboard.writeText(codeEl.textContent); } catch {}
    });

    async function pollNous(deviceCode, intervalSec) {
      if (!nousDialog.open || !deviceCode || isAuthorized || isPolling) return;
      isPolling = true;
      if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
      const fd = new FormData();
      fd.set('csrf_token', nousDialog.dataset.csrf);
      fd.set('action', 'nous_poll_token');
      fd.set('device_code', deviceCode);
      fd.set('name', (nameInput?.value || '').trim());
      try {
        const resp = await fetch(window.location.href, {
          method: 'POST',
          headers: { 'X-Requested-With': 'fetch' },
          body: fd
        });
        const ctype = resp.headers.get('content-type') || '';
        if (!ctype.includes('application/json')) {
          throw new Error(`Máy chủ trả về HTTP ${resp.status} (vui lòng tải lại trang).`);
        }
        const data = await resp.json();
        if (data.status === 'authorized') {
          isAuthorized = true;
          stopPolling();
          statusEl.textContent = `Đăng nhập thành công (${data.name || 'Nous OAuth'})! Đang tải lại…`;
          statusEl.classList.remove('text-danger');
          statusEl.classList.add('text-success');
          setTimeout(() => window.location.reload(), 500);
          return;
        }
        if (data.status === 'pending') {
          currentIntervalSec = Math.max(3, Number(data.interval || intervalSec || 5));
          if (nousDialog.open && currentDeviceCode === deviceCode) {
            pollTimer = setTimeout(() => pollNous(deviceCode, currentIntervalSec), currentIntervalSec * 1000);
          }
          return;
        }
        stopPolling();
        statusEl.textContent = data.detail || data.error || 'Xác thực Nous OAuth thất bại.';
        statusEl.classList.add('text-danger');
      } catch (err) {
        statusEl.textContent = err?.message || 'Lỗi kiểm tra xác nhận, đang thử lại…';
        statusEl.classList.add('text-danger');
        if (nousDialog.open && currentDeviceCode === deviceCode && !String(err?.message || '').includes('HTTP 403')) {
          pollTimer = setTimeout(() => pollNous(deviceCode, intervalSec || 5), 5000);
        }
      } finally {
        isPolling = false;
      }
    }

    function nudgePoll() {
      if (nousDialog.open && currentDeviceCode && !isAuthorized && !isPolling) {
        pollNous(currentDeviceCode, currentIntervalSec);
      }
    }
    window.addEventListener('focus', nudgePoll);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) nudgePoll();
    });
    checkNowBtn?.addEventListener('click', nudgePoll);

    startBtn?.addEventListener('click', async () => {
      startBtn.disabled = true;
      isAuthorized = false;
      statusEl.textContent = 'Đang lấy mã xác thực từ Nous Portal…';
      statusEl.classList.remove('text-danger', 'text-success');
      const fd = new FormData();
      fd.set('csrf_token', nousDialog.dataset.csrf);
      fd.set('action', 'nous_device_code');
      try {
        const resp = await fetch(window.location.href, {
          method: 'POST',
          headers: { 'X-Requested-With': 'fetch' },
          body: fd
        });
        const data = await resp.json();
        if (!resp.ok || !data.device_code) throw new Error(data.error || 'Không lấy được mã xác thực.');
        codeEl.textContent = data.user_code || '';
        linkEl.href = data.verification_uri_complete || data.verification_uri || 'https://portal.nousresearch.com/device';
        stepStart.hidden = true;
        stepCode.hidden = false;
        currentDeviceCode = data.device_code;
        currentIntervalSec = data.interval || 5;
        statusEl.textContent = 'Bấm "Mở Nous Portal để xác nhận", đăng nhập rồi chờ hệ thống tự kết nối…';
        pollNous(currentDeviceCode, currentIntervalSec);
      } catch (err) {
        statusEl.textContent = err.message;
        statusEl.classList.add('text-danger');
        startBtn.disabled = false;
      }
    });
  }

  const headersEditor = panel.querySelector('[data-custom-headers-editor]');
  if (headersEditor) {
    const list = headersEditor.querySelector('[data-headers-list]');
    const addBtn = headersEditor.querySelector('[data-add-header-row]');
    addBtn?.addEventListener('click', () => {
      if (!list) return;
      const row = document.createElement('div');
      row.className = 'custom-header-row';
      row.setAttribute('data-header-row', '');
      row.innerHTML = `
        <input type="text" class="form-control form-control-sm custom-header-key" name="header_name" maxlength="128" placeholder="Tên header (vd: HTTP-Referer)" aria-label="Tên header">
        <input type="text" class="form-control form-control-sm custom-header-val" name="header_value" maxlength="500" placeholder="Giá trị header" aria-label="Giá trị header">
        <button type="button" class="btn btn-sm btn-icon-only btn-icon-danger" data-remove-header-row title="Xóa header" aria-label="Xóa header"><i class="fa-regular fa-trash-can" aria-hidden="true"></i></button>
      `;
      list.appendChild(row);
      row.querySelector('input[name="header_name"]')?.focus();
    });
    headersEditor.addEventListener('click', event => {
      const removeBtn = event.target.closest('[data-remove-header-row]');
      if (!removeBtn) return;
      removeBtn.closest('[data-header-row]')?.remove();
    });
  }
})();
