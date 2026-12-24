/* Reuse ui-select, ui-file and uiToast; keep only review behavior here. */
(() => {
  'use strict';
  /* Submit feedback: show the kit's .is-loading spinner on the pressed button and block a second
     submit. The button stays enabled so its name/value still reaches the server. */
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!form.closest('.ui-workspace') || event.defaultPrevented) return;
    if (form.dataset.submitting === '1') { event.preventDefault(); return; }
    form.dataset.submitting = '1';
    const button = event.submitter || form.querySelector('button:not([type=button])');
    button?.classList.add('is-loading');
    button?.setAttribute('aria-busy', 'true');
  });
  window.addEventListener('pageshow', () => document.querySelectorAll('.ui-workspace form[data-submitting]').forEach(form => {
    delete form.dataset.submitting;
    form.querySelectorAll('.is-loading').forEach(button => { button.classList.remove('is-loading'); button.removeAttribute('aria-busy'); });
  }));
})();
(() => {
  'use strict';
  const form = document.querySelector('[data-review-form]');
  const data = document.getElementById('review-outcomes');
  if (!data) return;
  const outcomes = new Map(JSON.parse(data.textContent).map(item => [item.code, item]));
  const fields = [...document.querySelectorAll('[data-review-answer]')];
  const render = () => {
    let errors = 0;
    fields.forEach(field => {
      const result = outcomes.get(field.value);
      const detail = field.closest('.ui-field').querySelector('[data-outcome-detail]');
      if (result?.is_error) {
        errors += 1;
        detail.textContent = `Nhóm: ${result.error_group || 'Chưa phân loại'} · Bổ sung: ${result.supplement_by === 'shop' ? 'PGD' : result.supplement_by === 'customer' ? 'Khách hàng' : 'Chưa phân loại'}`;
      } else detail.textContent = '';
    });
    document.getElementById('review-error-count').textContent = errors;
    document.getElementById('review-projected-result').textContent = fields.some(field => field.value) ? (errors ? 'Không đạt' : 'Đạt') : 'Chưa đánh giá';
  };
  fields.forEach(field => field.addEventListener('change', render));
  render();
  if (!form) return;
  let timer = null, running = false, startPromise = null;
  const start = () => {
    if (running || startPromise) return startPromise;
    startPromise = fetch(form.dataset.startUrl, {method: 'POST', headers: {'X-CSRFToken': form.querySelector('[name=csrfmiddlewaretoken]').value}})
      .then(async response => { if (!response.ok) throw Error('Không thể bắt đầu đo thời gian. Hãy tải lại trang.'); return response.json(); })
      .then(data => {
        running = data.running;
        const started = Date.now();
        const update = () => { document.getElementById('review-timer').textContent = `${data.elapsed_seconds + (running ? Math.floor((Date.now() - started) / 1000) : 0)} giây${running ? '' : ' · Đã dừng'}`; };
        update(); if (running) timer = setInterval(update, 1000);
      }).catch(error => window.uiToast?.error(error.message)).finally(() => { startPromise = null; });
    return startPromise;
  };
  if (form.dataset.paused !== '1') start();
  else document.getElementById('review-timer').textContent += ' · Tạm dừng';
  fields.forEach(field => field.addEventListener('change', start));
  form.querySelector('textarea')?.addEventListener('input', start, {once: true});
  form.querySelector('[data-fill-valid]')?.addEventListener('click', () => {
    const valid = [...outcomes.values()].find(item => !item.is_error);
    if (!valid) return;
    fields.filter(field => field.dataset.suggested === '1' && !field.value).forEach(field => {
      field.value = valid.code;
      field.dispatchEvent(new Event('change', {bubbles: true}));
    });
    render();
  });
  window.addEventListener('pagehide', () => clearInterval(timer), {once: true});
})();
