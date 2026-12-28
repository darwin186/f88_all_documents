/* Reuse ui-select, ui-file and uiToast; keep only review behavior here. */
(() => {
  'use strict';
  /* Submit feedback: show the kit's .is-loading spinner on the pressed button and block a second
     submit. The button stays enabled so its name/value still reaches the server. */
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!form.closest('.ui-workspace') || event.defaultPrevented) return;
    if (form.dataset.submitting === '1') { event.preventDefault(); return; }
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) { event.preventDefault(); return; }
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
/* Filter bar: show or hide the less common filters. */
(() => {
  'use strict';
  const toggle = document.querySelector('[data-filter-toggle]');
  const more = document.getElementById('filter-more');
  toggle?.addEventListener('click', () => {
    more.hidden = !more.hidden;
    toggle.setAttribute('aria-expanded', String(!more.hidden));
    toggle.textContent = more.hidden ? 'Mở rộng' : 'Thu gọn';
  });
})();
/* Contract list: the add-to-batch bar appears once a row is selected. */
(() => {
  'use strict';
  const bar = document.querySelector('[data-selection-bar]');
  if (!bar) return;
  const all = document.querySelector('[data-select-all]');
  const rows = [...document.querySelectorAll('[data-select-row]')];
  const render = () => {
    const count = rows.filter(row => row.checked).length;
    bar.hidden = count === 0;
    bar.querySelector('[data-selection-count]').textContent = count;
    all.checked = count > 0 && count === rows.length;
    all.indeterminate = count > 0 && count < rows.length;
    all.disabled = rows.length === 0;
  };
  all.addEventListener('change', () => { rows.forEach(row => { row.checked = all.checked; }); render(); });
  rows.forEach(row => row.addEventListener('change', render));
  window.addEventListener('pageshow', render);
  render();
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
  let timer = null, running = false, startPromise = null, session = '', resume = false;
  /* Only the assigned reviewer's page has a start URL; an administrator's visit is not timed. */
  const start = () => {
    if (!form.dataset.startUrl || running || startPromise) return startPromise;
    startPromise = fetch(form.dataset.startUrl, {method: 'POST', headers: {'X-CSRFToken': form.querySelector('[name=csrfmiddlewaretoken]').value}})
      .then(async response => { if (!response.ok) throw Error('Không thể bắt đầu đo thời gian. Hãy tải lại trang.'); return response.json(); })
      .then(data => {
        running = data.running;
        session = data.session;
        const started = Date.now();
        const update = () => { document.getElementById('review-timer').textContent = `${data.elapsed_seconds + (running ? Math.floor((Date.now() - started) / 1000) : 0)} giây${running ? '' : ' · Đã dừng'}`; };
        clearInterval(timer);
        update(); if (running) timer = setInterval(update, 1000);
      }).catch(error => window.uiToast?.error(error.message)).finally(() => { startPromise = null; });
    return startPromise;
  };
  if (form.dataset.paused !== '1') start();
  else if (form.dataset.startUrl) document.getElementById('review-timer').textContent += ' · Tạm dừng';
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
  /* Leaving the review tab pauses the timer. Switching to the LOS tab does not fire pagehide. */
  window.addEventListener('pagehide', () => {
    clearInterval(timer);
    resume = running;
    if (!running) return;
    running = false;
    const body = new FormData();
    body.append('csrfmiddlewaretoken', form.querySelector('[name=csrfmiddlewaretoken]').value);
    body.append('session', session);
    navigator.sendBeacon(form.dataset.pauseUrl, body);
  });
  window.addEventListener('pageshow', event => { if (event.persisted && resume) start(); });
})();
