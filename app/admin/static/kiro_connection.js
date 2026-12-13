(() => {
  const dialog = document.getElementById('kiro-dialog');
  const trigger = document.querySelector('[data-kiro-import-open]');
  if (!dialog || !trigger) return;
  const form = dialog.querySelector('[data-kiro-form]');
  const method = form.querySelector('#kiro-method');
  const local = method.querySelector('option[value="local"]');
  const status = form.querySelector('[data-kiro-status]');
  const verification = form.querySelector('[data-kiro-verification]');
  const submit = form.querySelector('button[type="submit"]');
  let request;
  let pollTimer;

  function refreshFields() {
    for (const fields of form.querySelectorAll('[data-kiro-fields]')) {
      fields.disabled = fields.hidden = fields.dataset.kiroFields !== method.value;
    }
  }

  function resetActivity() {
    request?.abort();
    clearTimeout(pollTimer);
    submit.disabled = method.disabled = false;
    verification.hidden = true;
    status.textContent = '';
    status.classList.remove('text-danger');
  }

  async function api(path, body, signal) {
    const response = await fetch('/api/v1/admin-api/kiro/' + path, {
      method: body ? 'POST' : 'GET',
      headers: body ? {'Content-Type': 'application/json'} : {},
      body: body ? JSON.stringify(body) : undefined,
      signal,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Yêu cầu Kiro thất bại.');
    return data;
  }

  function finish(data) {
    if (!data.success && data.status !== 'success') throw new Error(data.message || 'Kết nối Kiro thất bại.');
    status.textContent = data.message;
    window.location.reload();
  }

  function showError(error, signal) {
    if (signal.aborted) return;
    resetActivity();
    status.textContent = error.message;
    status.classList.add('text-danger');
  }

  function poll(state, interval, signal) {
    pollTimer = setTimeout(async () => {
      try {
        const data = await api('oauth-poll?state=' + encodeURIComponent(state), {}, signal);
        if (data.status === 'pending') {
          poll(state, data.interval, signal);
        } else {
          finish(data);
        }
      } catch (error) {
        showError(error, signal);
      }
    }, interval * 1000);
  }

  trigger.addEventListener('click', async () => {
    resetActivity();
    form.reset();
    local.disabled = true;
    method.value = 'builder';
    refreshFields();
    dialog.showModal();
    const controller = new AbortController();
    request = controller;
    try {
      const data = await api('detect-local-token', null, controller.signal);
      local.disabled = !data.found;
      if (data.found && method.value === 'builder') {
        method.value = 'local';
        refreshFields();
      }
    } catch {
      // Keep the sign-in methods available if the local session cannot be checked.
    }
  });

  for (const button of dialog.querySelectorAll('[data-kiro-close]')) {
    button.addEventListener('click', () => dialog.close());
  }
  dialog.addEventListener('close', () => {
    resetActivity();
    form.reset();
    trigger.focus();
  });
  method.addEventListener('change', () => {
    resetActivity();
    refreshFields();
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    const selected = method.value;
    resetActivity();
    const controller = new AbortController();
    request = controller;
    submit.disabled = method.disabled = true;
    status.textContent = 'Đang kết nối Kiro…';
    try {
      if (selected === 'builder' || selected === 'iam') {
        const path = selected === 'builder' ? 'builder-id-start-oauth' : 'iam-start-oauth';
        const data = await api(path, body, controller.signal);
        const link = verification.querySelector('[data-kiro-verify-link]');
        link.href = data.auth_url;
        verification.querySelector('[data-kiro-code]').textContent = data.user_code;
        verification.hidden = false;
        status.textContent = 'Mở trang AWS, xác nhận mã rồi quay lại đây.';
        poll(data.state, data.interval, controller.signal);
      } else {
        if (selected === 'local') body.use_local = true;
        finish(await api('import-token', body, controller.signal));
      }
    } catch (error) {
      showError(error, controller.signal);
    }
  });
})();
