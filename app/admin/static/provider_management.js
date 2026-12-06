(() => {
  const panel = document.querySelector('.gemini-page');
  if (!panel) return;
  const thinking = panel.querySelector('[data-provider-thinking]');
  function syncThinkingModelLabels() {
    if (!thinking) return;
    const mode = thinking.value;
    panel.querySelectorAll('[data-model-chip]').forEach(chip => {
      if (chip.dataset.providerId !== 'google') return;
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
  panel.addEventListener('submit', event => {
    if (!thinking || !event.target.elements.action?.value.startsWith('test')) return;
    const input = document.createElement('input');
    input.type = 'hidden';
    input.name = 'thinking';
    input.value = thinking.value;
    event.target.append(input);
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
  if (!dialog) return;
  const trigger = document.querySelector('[data-add-provider-key]');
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
})();
