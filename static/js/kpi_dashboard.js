/* Trang Chỉ tiêu chứng từ: dựng báo cáo từ JSON do kpi_reports.py trả về. Biểu đồ: ui-charts.js. */
(function () {
  'use strict';
  const root = document.getElementById('kpi-report');
  const source = document.getElementById('kpi-report-data');
  if (!root || !source) return;
  const { h, format, card, columns, line, spark, segments, bars, heatmap, hover, empty } = window.uiCharts;
  const data = JSON.parse(source.textContent);
  const C = { good: 'var(--uc-good)', warn: 'var(--uc-warn)', bad: 'var(--uc-bad)', idle: 'var(--uc-idle)', other: 'var(--uc-other)' };
  const pct = 'percent';

  const monthName = key => `Tháng ${Number(key.slice(5))}/${key.slice(0, 4)}`;
  const monthTick = row => `${Number(row.month.slice(5))}/${row.month.slice(2, 4)}`;
  const day = value => (value ? value.slice(0, 10).split('-').reverse().join('/') : '—');
  const timeline = { title: row => monthName(row.month), xLabel: monthTick };
  const count = (label, key, unit) => ({ label, key, unit });
  const monthColumn = { label: 'Tháng', text: true, render: row => monthName(row.month) };

  /* ---- Thẻ số ---- */
  function delta(item) {
    if (item.change === null) return null;
    const amount = format(Math.abs(item.change), pct).replace('%', item.unit === pct ? ' điểm' : '%');
    if (!item.change) return h('div', { class: 'uc-delta' }, 'Không đổi so với kỳ trước');
    const better = item.good && (item.change > 0) === (item.good === 'up');
    return h('div', { class: 'uc-delta' + (item.good ? (better ? ' is-good' : ' is-bad') : '') },
      `${item.change > 0 ? '▲ Tăng' : '▼ Giảm'} ${amount} so với kỳ trước`);
  }
  // Mục tiêu "up" là mức sàn, "down" là mức trần.
  const reached = (value, target, good) => (good === 'up' ? value >= target : value <= target);
  function meter(value, target, good = 'up') {
    const bar = h('div', { class: 'uc-bar is-meter' },
      h('i', { color: (target && value !== null ? reached(value, target, good) : good === 'up') ? C.good : C.bad, 'width%': Math.min(100, value || 0) }));
    if (target) {
      const tick = h('span', { class: 'uc-tick' });
      tick.style.left = Math.min(100, target) + '%';
      bar.append(tick);
    }
    return bar;
  }
  function kpis(items) {
    const [hero, ...rest] = items;
    const node = h('section', { class: 'uc-kpis', 'aria-label': 'Số liệu chính' });
    node.style.setProperty('--cols', Math.ceil(rest.length / 2));
    const tile = (item, isHero) => h('div', { class: 'uc-kpi' + (isHero ? ' is-hero' : '') },
      h('div', { class: 'uc-kpi-label' }, item.label), h('div', { class: 'uc-kpi-value' }, format(item.value, item.unit)), delta(item),
      isHero && item.unit === pct ? meter(item.value, item.target, item.good) : null,
      item.target ? h('div', { class: 'uc-target-note' }, targetText(item)) : null,
      item.note ? h('div', { class: 'uc-kpi-note' }, item.note) : null);
    node.append(tile(hero, true), ...rest.map(item => tile(item)));
    if (rest.length % 2) node.append(h('div', { class: 'uc-kpi' }));
    return node;
  }
  function targetText(item) {
    const label = `${item.good === 'up' ? 'Mục tiêu từ' : 'Mức trần'} ${format(item.target, pct)}`;
    if (item.value === null) return label;
    return `${label}: ${reached(item.value, item.target, item.good) ? 'đạt' : 'chưa đạt'}`;
  }

  /* ---- Bảng có tìm kiếm, sắp xếp, xem thêm ---- */
  function dataTable(options) {
    const page = 15;
    let shown = page, query = '', sortKey = null, direction = -1, filter = null;
    const body = h('tbody'), total = h('span', { class: 'uc-count', role: 'status' });
    const more = h('button', { type: 'button', class: 'ui-btn ui-btn-secondary ui-btn-sm uc-more' }, 'Xem thêm');
    const headers = options.columns.map(column => h('th', { scope: 'col', class: column.text ? 'is-text' : null },
      column.key ? h('button', { type: 'button', class: 'uc-sort', onclick: () => sort(column) }, column.label) : column.label));
    function sort(column) {
      direction = sortKey === column.key ? -direction : (column.text ? 1 : -1);
      sortKey = column.key;
      headers.forEach((node, index) => {
        const current = options.columns[index].key === sortKey;
        if (current) node.setAttribute('aria-sort', direction > 0 ? 'ascending' : 'descending'); else node.removeAttribute('aria-sort');
        if (node.firstChild.tagName === 'BUTTON') node.firstChild.textContent = options.columns[index].label + (current ? (direction > 0 ? ' ↑' : ' ↓') : '');
      });
      draw();
    }
    function draw() {
      let rows = options.rows.filter(row => (!filter || filter(row)) && (!query || options.search.some(key => String(row[key] ?? '').toLocaleLowerCase('vi').includes(query))));
      if (sortKey) rows = rows.slice().sort((a, b) => {
        const left = a[sortKey], right = b[sortKey];
        if (left === null || left === undefined) return 1;
        if (right === null || right === undefined) return -1;
        return direction * (typeof left === 'string' ? left.localeCompare(String(right), 'vi') : left - right);
      });
      body.replaceChildren(...rows.slice(0, shown).map(row => h('tr', {}, options.columns.map(column =>
        h('td', { class: column.text ? 'is-text' : null }, column.render ? column.render(row) : column.text ? row[column.key] || '—' : format(row[column.key], column.unit))))));
      if (!rows.length) body.append(h('tr', {}, h('td', { class: 'uc-empty', colspan: options.columns.length }, 'Không có dòng phù hợp.')));
      total.textContent = `${format(rows.length)} dòng`;
      more.hidden = rows.length <= shown;
    }
    more.addEventListener('click', () => { shown += 50; draw(); });
    const search = h('input', { type: 'search', class: 'uc-search', placeholder: options.placeholder, 'aria-label': options.placeholder });
    search.addEventListener('input', () => { query = search.value.trim().toLocaleLowerCase('vi'); shown = page; draw(); });
    const chips = (options.filters || []).map((item, index) => h('button', { type: 'button', class: 'uc-chip', 'aria-pressed': String(!index), onclick: event => {
      filter = item.test; shown = page;
      chips.forEach(chip => chip.setAttribute('aria-pressed', String(chip === event.currentTarget)));
      draw();
    } }, item.label));
    draw();
    return h('div', {}, h('div', { class: 'uc-tools' }, search, chips, total),
      h('div', { class: 'uc-scroll' }, h('table', { class: 'uc-table' }, h('thead', {}, h('tr', {}, headers)), body)), more);
  }

  /* ---- Danh sách tỉ lệ theo đơn vị, mở được từng cấp ---- */
  function chevron() {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 12 12'); svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    Object.entries({ d: 'M4 2l4 4-4 4', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.6', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }).forEach(([key, value]) => path.setAttribute(key, value));
    svg.append(path);
    return svg;
  }
  function meters(rows, options) {
    const limit = options.limit || 12;
    const build = (items, depth) => {
      const list = h('ul', { class: 'uc-rows' });
      const make = row => {
        const children = options.children ? options.children(row, depth) : null;
        const label = h('span', {}, row.name);
        const code = row.code ? h('small', {}, row.code) : null;
        const item = h('li');
        let name;
        if (children && children.length) {
          name = h('button', { type: 'button', class: 'uc-row-btn', 'aria-expanded': 'false' }, chevron(), label, code);
          let nested = null;
          name.addEventListener('click', () => {
            const open = name.getAttribute('aria-expanded') !== 'true';
            name.setAttribute('aria-expanded', String(open));
            if (!nested) { nested = build(children, depth + 1); item.append(nested); }
            nested.hidden = !open;
          });
        } else name = h('div', { class: 'uc-row-name', title: row.name }, label, code);
        item.prepend(h('div', { class: 'uc-row' }, name,
          hover(meter(row[options.key], options.target), row.name, options.details(row)),
          h('div', { class: 'uc-row-value' }, format(row[options.key], pct)), options.action ? options.action(row, depth) : null));
        return item;
      };
      list.append(...items.slice(0, limit).map(make));
      if (items.length <= limit) return list;
      const button = h('button', { type: 'button', class: 'ui-btn ui-btn-ghost ui-btn-sm uc-more' }, `Xem thêm ${items.length - limit}`);
      button.addEventListener('click', () => { list.append(...items.slice(limit).map(make)); button.remove(); });
      return h('div', {}, list, button);
    };
    return rows.length ? build(rows, 0) : empty();
  }

  const filled = parts => parts.filter(part => part.value > 0);
  const state = (color, label) => h('span', { class: 'uc-state', color }, label);
  const thin = parts => { const node = segments(parts, { thin: true }); node.style.minWidth = '120px'; return node; };

  /* ================= Từng báo cáo ================= */
  const views = {
    overview() {
      return data.sections.map((section, index) => {
        const lead = section.lead;
        const query = new URLSearchParams(location.search);
        query.set('tab', section.key);
        return h('a', { class: 'uc-card uc-section uc-span-' + (index < 2 ? 6 : 4), href: '?' + query },
          h('h3', { class: 'uc-title' }, section.title),
          h('div', { class: 'uc-kpi-note' }, lead.label),
          h('div', { class: 'uc-kpi-value' }, format(lead.value, lead.unit)), delta(lead),
          lead.target ? h('div', { class: 'uc-target-note' }, targetText(lead)) : null,
          spark(section.trend, C.good),
          h('dl', { class: 'uc-facts' }, section.supporting.map(item => h('div', {}, h('dt', {}, item.label), h('dd', {}, format(item.value, item.unit))))));
      });
    },

    receive() {
      const t = data.totals;
      const parts = row => [
        { label: 'Đúng hạn', color: C.good, value: row.on_time }, { label: 'Trễ hạn', color: C.warn, value: row.late, dark: true },
        { label: 'Đã nhận, chưa chấm hạn', color: C.other, value: row.unrated, dark: true },
        { label: 'Chưa nhận', color: C.idle, value: row.pending, dark: true }, { label: 'Trạng thái khác', color: C.bad, value: row.other }];
      const details = row => [
        { color: C.good, label: 'đúng hạn', value: format(row.on_time) }, { color: C.warn, label: 'trễ hạn', value: format(row.late) },
        { color: C.idle, label: 'chưa nhận', value: format(row.pending) }, { label: 'phát sinh', value: format(row.total) }];
      const counts = [count('Phát sinh', 'total'), count('Đúng hạn', 'on_time'), count('Trễ hạn', 'late'), count('Chưa nhận', 'pending'), count('Tỉ lệ đúng hạn', 'on_time_rate', pct)];
      const nameColumn = { label: 'Đơn vị', key: 'name', text: true };
      const download = row => {
        if (!row.id) return null;
        const query = new URLSearchParams({ shop_id: row.id, start_date: data.filters.start_date, end_date: data.filters.end_date });
        if (data.filters.folder_type_id) query.set('folder_type_id', data.filters.folder_type_id);
        return h('a', { href: `${root.dataset.exportUrl}?${query}`, 'aria-label': `Tải CSV ${row.name}` }, 'CSV');
      };
      return [
        kpis(data.summary),
        card({ title: 'Quyển phát sinh đang ở đâu', note: 'Tỉ trọng trên tổng số quyển phát sinh trong kỳ', legend: filled(parts(t)),
          table: { columns: [{ label: 'Nhóm', key: 'label', text: true }, count('Số quyển', 'value')], rows: parts(t) } }, segments(parts(t))),
        card({ span: 6, title: 'Tỉ lệ nhận đúng hạn', note: '12 tháng đến cuối kỳ, trên số quyển đã nhận',
          legend: [{ label: 'Đúng hạn', color: C.good, line: true }, { label: `Mục tiêu ${format(data.target, pct)}`, target: true }],
          table: { columns: [monthColumn, ...counts], rows: data.trend } },
        line({ ...timeline, data: data.trend, key: 'on_time_rate', color: C.good, target: data.target, label: 'Tỉ lệ nhận đúng hạn theo tháng', seriesLabel: 'đúng hạn', extra: row => [{ label: 'quyển đã nhận', value: format(row.received) }] })),
        card({ span: 6, title: 'Số quyển phát sinh', note: '12 tháng đến cuối kỳ, theo tình trạng hiện tại',
          legend: [{ label: 'Đúng hạn', color: C.good }, { label: 'Trễ hạn', color: C.warn }, { label: 'Chưa nhận', color: C.idle }],
          table: { columns: [monthColumn, ...counts], rows: data.trend } },
        columns({ ...timeline, data: data.trend, label: 'Số quyển phát sinh theo tháng', series: [
          { key: 'on_time', label: 'đúng hạn', color: C.good }, { key: 'late', label: 'trễ hạn', color: C.warn }, { key: 'pending', label: 'chưa nhận', color: C.idle }],
        extra: row => [{ label: 'phát sinh', value: format(row.total) }] })),
        card({ span: 7, title: 'Đúng hạn theo vùng', note: `Thấp nhất ở trên. Vạch đen là mục tiêu ${format(data.target, pct)}. Mở vùng để xem khu vực và PGD.`,
          table: { columns: [nameColumn, ...counts], rows: data.regions } },
        meters(data.regions, { key: 'on_time_rate', target: data.target, details, children: (row, depth) => (depth ? row.shops : row.areas), action: (row, depth) => (depth === 2 ? h('span', { class: 'uc-table' }, download(row)) : null) })),
        card({ span: 5, title: 'Quyển chưa nhận đã chờ bao lâu', note: 'Tính từ ngày phát sinh đến hôm nay',
          table: { columns: [{ label: 'Thời gian chờ', key: 'label', text: true }, count('Số quyển', 'count')], rows: data.pending_aging } },
        bars(data.pending_aging, { key: 'count', color: C.idle, valueLabel: 'quyển chưa nhận', emptyText: 'Đã nhận hết quyển trong kỳ.' })),
        card({ title: 'Phòng giao dịch', note: 'Nhiều quyển trễ và chưa nhận nhất ở trên. Bấm tiêu đề cột để sắp xếp.' },
          dataTable({ rows: data.shops, search: ['name', 'region', 'code'], placeholder: 'Tìm PGD hoặc vùng', columns: [
            { label: 'PGD', key: 'name', text: true }, { label: 'Vùng', key: 'region', text: true },
            { label: 'Tình trạng', text: true, render: row => thin(parts(row)) }, ...counts, { label: 'Chi tiết', render: download }] })),
      ];
    },

    quality() {
      const t = data.totals;
      const parts = row => [
        { label: 'Đạt', color: C.good, value: row.passed }, { label: 'Yêu cầu bổ sung', color: C.warn, value: row.additional, dark: true },
        { label: 'Không đạt', color: C.bad, value: row.failed }, { label: 'Đã nhận, chờ duyệt', color: C.idle, value: row.waiting, dark: true },
        { label: 'Chưa nhận quyển', color: C.other, value: row.not_received, dark: true }];
      const counts = [count('Phát sinh', 'total'), count('Đã duyệt', 'checked'), count('Đạt', 'passed'), count('Bổ sung', 'additional'), count('Không đạt', 'failed'), count('Tỉ lệ đạt', 'pass_rate', pct)];
      const details = row => [{ color: C.good, label: 'đạt', value: format(row.passed) }, { color: C.warn, label: 'yêu cầu bổ sung', value: format(row.additional) },
        { color: C.bad, label: 'không đạt', value: format(row.failed) }, { label: 'đã duyệt', value: format(row.checked) }];
      return [
        kpis(data.summary),
        card({ title: 'Chứng từ phát sinh đang ở đâu', note: 'Tỉ trọng trên tổng số chứng từ cần duyệt', legend: filled(parts(t)),
          table: { columns: [{ label: 'Nhóm', key: 'label', text: true }, count('Chứng từ', 'value')], rows: parts(t) } }, segments(parts(t))),
        card({ span: 6, title: 'Tỉ lệ đạt', note: '12 tháng đến cuối kỳ, trên số chứng từ đã duyệt', table: { columns: [monthColumn, ...counts], rows: data.trend } },
          line({ ...timeline, data: data.trend, key: 'pass_rate', color: C.good, label: 'Tỉ lệ đạt theo tháng', seriesLabel: 'đạt', extra: row => [{ label: 'chứng từ đã duyệt', value: format(row.checked) }] })),
        card({ span: 6, title: 'Kết quả duyệt', note: '12 tháng đến cuối kỳ, theo ngày phát sinh', legend: parts(t).slice(0, 3), table: { columns: [monthColumn, ...counts], rows: data.trend } },
          columns({ ...timeline, data: data.trend, label: 'Kết quả duyệt theo tháng', series: [
            { key: 'passed', label: 'đạt', color: C.good }, { key: 'additional', label: 'yêu cầu bổ sung', color: C.warn }, { key: 'failed', label: 'không đạt', color: C.bad }] })),
        card({ span: 6, title: 'Lý do chưa đạt', note: 'Theo trạng thái duyệt hiện tại', table: { columns: [{ label: 'Trạng thái', key: 'name', text: true }, count('Chứng từ', 'count')], rows: data.reasons } },
          bars(data.reasons, { key: 'count', color: C.warn, valueLabel: 'chứng từ', emptyText: 'Không có chứng từ chưa đạt.' })),
        card({ span: 6, title: 'Tỉ lệ đạt theo vùng', note: 'Vùng nhiều chứng từ chưa đạt nhất ở trên', table: { columns: [{ label: 'Vùng', key: 'name', text: true }, ...counts], rows: data.regions } },
          meters(data.regions, { key: 'pass_rate', details })),
        card({ title: 'Loại chứng từ', note: 'Nhiều chứng từ chưa đạt nhất ở trên' },
          dataTable({ rows: data.document_types, search: ['name'], placeholder: 'Tìm loại chứng từ', columns: [{ label: 'Loại chứng từ', key: 'name', text: true }, { label: 'Tình trạng', text: true, render: row => thin(parts(row)) }, ...counts] })),
        card({ title: 'Phòng giao dịch', note: '100 PGD có nhiều chứng từ chưa đạt nhất' },
          dataTable({ rows: data.shops, search: ['name', 'code'], placeholder: 'Tìm PGD', columns: [{ label: 'PGD', key: 'name', text: true }, { label: 'Tình trạng', text: true, render: row => thin(parts(row)) }, ...counts] })),
      ];
    },

    feedback() {
      const counts = [count('Đã ghi nhận', 'reviewed'), count('Có lỗi', 'with_issue'), count('Lượt lỗi', 'issues'), count('Tỉ lệ có lỗi', 'issue_rate', pct)];
      return [
        kpis(data.summary),
        card({ span: 6, title: 'Lỗi thường gặp', note: 'Số lượt lỗi trong kỳ, một quyển có thể có nhiều lỗi', table: { columns: [{ label: 'Loại lỗi', key: 'name', text: true }, count('Lượt lỗi', 'count')], rows: data.types } },
          bars(data.types, { key: 'count', color: C.bad, valueLabel: 'lượt lỗi', emptyText: 'Không có lỗi trong kỳ.' })),
        card({ span: 6, title: 'Quyển đã ghi nhận tình trạng', note: '12 tháng đến cuối kỳ', legend: [{ label: 'Không lỗi', color: C.good }, { label: 'Có lỗi', color: C.bad }], table: { columns: [monthColumn, ...counts], rows: data.trend } },
          columns({ ...timeline, data: data.trend, label: 'Quyển đã ghi nhận theo tháng', series: [{ key: 'clean', label: 'không lỗi', color: C.good }, { key: 'with_issue', label: 'có lỗi', color: C.bad }],
            extra: row => [{ label: 'tỉ lệ có lỗi', value: format(row.issue_rate, pct) }] })),
        card({ span: 5, title: 'Quyển có lỗi theo vùng', table: { columns: [{ label: 'Vùng', key: 'name', text: true }, ...counts], rows: data.regions } },
          bars(data.regions, { key: 'with_issue', color: C.bad, valueLabel: 'quyển có lỗi', extra: row => [{ label: 'tỉ lệ có lỗi', value: format(row.issue_rate, pct) }] })),
        card({ span: 7, title: 'Phòng giao dịch có lỗi', note: 'Tối đa 100 PGD nhiều lỗi nhất' },
          dataTable({ rows: data.shops, search: ['name', 'code'], placeholder: 'Tìm PGD', columns: [{ label: 'PGD', key: 'name', text: true }, ...counts] })),
      ];
    },

    borrow() {
      const t = data.totals;
      const parts = row => [
        { label: 'Trả đúng hạn', color: C.good, value: row.returned_on_time }, { label: 'Trả trễ', color: C.warn, value: row.returned_late, dark: true },
        { label: 'Đã trả, thiếu ngày hẹn', color: C.other, value: row.returned_undated, dark: true },
        { label: 'Đang mượn, trong hạn', color: C.idle, value: row.active_ok, dark: true }, { label: 'Quá hạn hoặc thất lạc', color: C.bad, value: row.overdue + row.lost }];
      const counts = [count('Lượt mượn', 'total'), count('Trả đúng hạn', 'returned_on_time'), count('Trả trễ', 'returned_late'), count('Đang mượn', 'active'), count('Quá hạn', 'overdue'), count('Tỉ lệ quá hạn', 'overdue_rate', pct)];
      const states = { overdue: [C.bad, 'Quá hạn'], active: [C.idle, 'Đang mượn'], returned_late: [C.warn, 'Trả trễ'], returned_on_time: [C.good, 'Trả đúng hạn'], returned: [C.other, 'Đã trả'], lost: [C.bad, 'Thất lạc'] };
      return [
        kpis(data.summary),
        card({ title: 'Lượt mượn trong kỳ đang ở đâu', note: `Phiếu đã bàn giao, chờ hoàn trả: ${format(data.pending_requests)}`, legend: filled(parts(t)),
          table: { columns: [{ label: 'Nhóm', key: 'label', text: true }, count('Lượt', 'value')], rows: parts(t) } }, segments(parts(t))),
        card({ span: 7, title: 'Lượt mượn theo tháng', note: '12 tháng đến cuối kỳ, theo ngày mượn', legend: parts(t).filter((_part, index) => index !== 2), table: { columns: [monthColumn, ...counts], rows: data.trend } },
          columns({ ...timeline, data: data.trend.map(row => ({ ...row, risk: row.overdue + row.lost })), label: 'Lượt mượn theo tháng', series: [
            { key: 'returned_on_time', label: 'trả đúng hạn', color: C.good }, { key: 'returned_late', label: 'trả trễ', color: C.warn },
            { key: 'active_ok', label: 'đang mượn', color: C.idle }, { key: 'risk', label: 'quá hạn hoặc thất lạc', color: C.bad }] })),
        card({ span: 5, title: 'Đã quá hạn bao lâu', note: 'Các lượt đang mượn, tính đến hôm nay', table: { columns: [{ label: 'Quá hạn', key: 'label', text: true }, count('Lượt', 'count')], rows: data.overdue_aging } },
          bars(data.overdue_aging, { key: 'count', color: C.bad, valueLabel: 'lượt quá hạn', emptyText: 'Không có lượt nào quá hạn.' })),
        card({ title: 'Phòng ban mượn theo tháng', note: '12 phòng ban mượn nhiều nhất trong 12 tháng đến cuối kỳ' },
          heatmap({ rows: data.heatmap.rows, columns: data.heatmap.months.map(month => monthTick({ month })), unitLabel: 'lượt mượn' })),
        card({ title: 'Theo phòng ban', note: 'Nhiều lượt quá hạn nhất ở trên' },
          dataTable({ rows: data.departments, search: ['name'], placeholder: 'Tìm phòng ban', columns: [{ label: 'Phòng ban', key: 'name', text: true }, { label: 'Tình trạng', text: true, render: row => thin(parts(row)) }, ...counts] })),
        card({ title: 'Chi tiết lượt mượn', note: 'Tối đa 200 lượt quá hạn lâu nhất và 300 lượt gần nhất trong kỳ' },
          dataTable({ rows: data.rows, search: ['borrower', 'document_code', 'contract_code', 'note'], placeholder: 'Tìm phòng ban, mã chứng từ, HĐ/GNN',
            filters: [{ label: 'Tất cả', test: null }, { label: 'Quá hạn', test: row => row.state === 'overdue' }, { label: 'Trả trễ', test: row => row.state === 'returned_late' }, { label: 'Thất lạc', test: row => row.state === 'lost' }],
            columns: [{ label: 'Phòng ban', key: 'borrower', text: true }, { label: 'Mã chứng từ', key: 'document_code', text: true }, { label: 'HĐ/GNN', key: 'contract_code', text: true },
              { label: 'Ngày mượn', key: 'borrow_date', text: true, render: row => day(row.borrow_date) }, { label: 'Hẹn trả', key: 'appointment_date', text: true, render: row => day(row.appointment_date) },
              { label: 'Ngày trả', key: 'return_date', text: true, render: row => day(row.return_date) }, { label: 'Tình trạng', key: 'state', text: true, render: row => state(...states[row.state]) },
              { label: 'Số ngày trễ', key: 'days_late', render: row => (row.days_late ? format(row.days_late) : '—') }, { label: 'Lý do mượn', key: 'note', text: true }] })),
      ];
    },

    lost() {
      const named = label => ({ columns: [{ label, key: 'name', text: true }, count('Chứng từ', 'count')] });
      const chart = rows => bars(rows, { key: 'count', color: C.bad, valueLabel: 'chứng từ thất lạc', emptyText: 'Không có chứng từ thất lạc.' });
      return [
        kpis(data.summary),
        card({ span: 6, title: 'Thất lạc theo tháng phát sinh', note: 'Hệ thống chưa lưu ngày báo mất nên dùng ngày phát sinh',
          legend: [{ label: 'Chứng từ', color: C.bad }], table: { columns: [monthColumn, count('Chứng từ', 'documents'), count('Quyển', 'folders')], rows: data.trend } },
        columns({ ...timeline, data: data.trend, label: 'Chứng từ thất lạc theo tháng', emptyText: 'Không có chứng từ thất lạc trong 12 tháng.', series: [{ key: 'documents', label: 'chứng từ', color: C.bad }], extra: row => [{ label: 'quyển', value: format(row.folders) }] })),
        card({ span: 6, title: 'Theo loại chứng từ', table: { ...named('Loại chứng từ'), rows: data.document_types } }, chart(data.document_types)),
        card({ span: 6, title: 'Theo vùng', table: { ...named('Vùng'), rows: data.regions } }, chart(data.regions)),
        card({ span: 6, title: 'Theo phòng giao dịch', note: 'Tối đa 20 PGD', table: { ...named('PGD'), rows: data.shops } }, chart(data.shops)),
        card({ title: 'Danh sách chứng từ thất lạc', note: '200 chứng từ phát sinh gần nhất trong kỳ' },
          dataTable({ rows: data.rows, search: ['document_code', 'shop', 'contract_code'], placeholder: 'Tìm mã chứng từ, PGD, HĐ/GNN', columns: [
            { label: 'Mã chứng từ', key: 'document_code', text: true }, { label: 'PGD', key: 'shop', text: true }, { label: 'Loại chứng từ', key: 'document_type', text: true },
            { label: 'HĐ/GNN', key: 'contract_code', text: true }, { label: 'Ngày phát sinh', key: 'created_date', text: true, render: row => day(row.created_date) }, { label: 'Ghi chú', key: 'note', text: true }] })),
      ];
    },

    productivity() {
      const hourLabel = row => `${row.hour}h`;
      return [
        kpis(data.summary),
        card({ title: 'Hoạt động theo giờ trong ngày', note: 'Tổng số phút hoạt động trong kỳ', table: { columns: [{ label: 'Giờ', text: true, render: hourLabel }, count('Phút', 'minutes'), count('Người', 'users')], rows: data.hours } },
          columns({ data: data.hours, title: row => `${row.hour}h đến ${row.hour + 1}h`, xLabel: hourLabel, label: 'Phút hoạt động theo giờ', series: [{ key: 'minutes', label: 'phút', color: C.good }], extra: row => [{ label: 'người', value: format(row.users) }] })),
        card({ title: 'Nhóm hoạt động lúc nào', note: 'Số phút hoạt động theo phòng ban và giờ' },
          heatmap({ rows: data.heatmap, columns: data.hours.map(hourLabel), unitLabel: 'phút' })),
        card({ title: 'Theo người dùng', note: 'Thời gian mở hệ thống, không phải số chứng từ đã xử lý' },
          dataTable({ rows: data.users, search: ['name', 'username', 'department'], placeholder: 'Tìm người dùng hoặc phòng ban', columns: [
            { label: 'Người dùng', key: 'name', text: true }, { label: 'Tài khoản', key: 'username', text: true }, { label: 'Phòng ban', key: 'department', text: true }, count('Phút', 'minutes'), count('Ngày hoạt động', 'days')] })),
      ];
    },
  };

  root.replaceChildren(...views[data.report]().flat());
})();
