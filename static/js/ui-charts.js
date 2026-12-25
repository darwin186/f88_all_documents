/* F88 Documents UI Kit: Chart. Spec: docs/ui-kit/components/chart.md
   Không phụ thuộc thư viện ngoài. Mọi chuỗi dữ liệu đi qua textContent, không dùng innerHTML. */
(function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const integer = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 });
  const decimal = new Intl.NumberFormat('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const compact = new Intl.NumberFormat('vi-VN', { notation: 'compact', maximumFractionDigits: 1 });

  function format(value, unit) {
    if (value === null || value === undefined) return '—';
    if (unit === 'percent') return decimal.format(value) + '%';
    if (unit === 'hours') return decimal.format(value);
    return integer.format(value);
  }

  function fill(node, attrs, children) {
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (key === 'color') node.style.setProperty('--c', value);
      else if (key === 'width%') node.style.width = value + '%';
      else node.setAttribute(key, value === true ? '' : value);
    });
    children.flat().forEach(child => {
      if (child !== null && child !== undefined && child !== false) node.append(child);
    });
    return node;
  }
  const h = (tag, attrs, ...children) => fill(document.createElement(tag), attrs, children);
  const s = (tag, attrs, ...children) => fill(document.createElementNS(NS, tag), attrs, children);

  /* ---- Tooltip dùng chung ---- */
  let tip;
  function showTip(x, y, title, rows) {
    if (!tip) {
      tip = h('div', { class: 'uc-tip', role: 'status', hidden: true });
      document.body.append(tip);
    }
    tip.replaceChildren(h('div', { class: 'uc-tip-title' }, title), ...rows.map(row => h('div', { class: 'uc-tip-row' },
      h('span', { class: 'uc-key uc-key-line' + (row.target ? ' uc-key-target' : ''), color: row.color || 'transparent' }),
      h('b', {}, row.value), h('span', {}, row.label))));
    tip.hidden = false;
    const box = tip.getBoundingClientRect();
    const left = x + 14 + box.width > innerWidth - 8 ? x - box.width - 14 : x + 14;
    tip.style.left = Math.max(8, left) + 'px';
    tip.style.top = Math.max(8, Math.min(innerHeight - box.height - 8, y - box.height / 2)) + 'px';
  }
  function hideTip() { if (tip) tip.hidden = true; }
  addEventListener('scroll', hideTip, { passive: true, capture: true });
  addEventListener('keydown', event => { if (event.key === 'Escape') hideTip(); });

  function hover(node, title, rows) {
    node.addEventListener('pointermove', event => showTip(event.clientX, event.clientY, title, rows));
    node.addEventListener('pointerleave', hideTip);
    return node;
  }

  /* ---- Bảng số ---- */
  function table(columns, rows) {
    const cellClass = column => (column.text ? 'is-text' : null);
    return h('div', { class: 'uc-scroll' }, h('table', { class: 'uc-table' },
      h('thead', {}, h('tr', {}, columns.map(column => h('th', { scope: 'col', class: cellClass(column) }, column.label)))),
      h('tbody', {}, rows.map(row => h('tr', {}, columns.map(column =>
        h('td', { class: cellClass(column) }, column.render ? column.render(row) : column.text ? (row[column.key] ?? '') : format(row[column.key], column.unit))))))));
  }

  /* ---- Thẻ: tiêu đề, chú giải, nút chuyển Bảng số / Biểu đồ ---- */
  function card(options, body) {
    const node = h('figure', { class: 'uc-card' + (options.span ? ' uc-span-' + options.span : '') });
    const content = h('div', {}, options.legend ? legend(options.legend) : null, body);
    const head = h('figcaption', { class: 'uc-head' },
      h('div', {}, h('h3', { class: 'uc-title' }, options.title), options.note ? h('p', { class: 'uc-note' }, options.note) : null));
    node.append(head, content);
    if (options.table && options.table.rows.length) {
      const data = table(options.table.columns, options.table.rows);
      data.hidden = true;
      const button = h('button', { type: 'button', class: 'uc-toggle', 'aria-pressed': 'false', 'aria-label': 'Xem bảng số: ' + options.title }, 'Bảng số');
      button.addEventListener('click', () => {
        data.hidden = !data.hidden;
        content.hidden = !data.hidden;
        button.textContent = data.hidden ? 'Bảng số' : 'Biểu đồ';
        button.setAttribute('aria-pressed', String(!data.hidden));
      });
      head.append(button);
      node.append(data);
    }
    return node;
  }
  function legend(items) {
    return h('ul', { class: 'uc-legend' }, items.map(item => h('li', {},
      h('span', { class: 'uc-key' + (item.line ? ' uc-key-line' : '') + (item.target ? ' uc-key-target' : ''), color: item.color }), item.label)));
  }
  const empty = text => h('p', { class: 'uc-empty' }, text || 'Không có dữ liệu trong kỳ này.');

  /* ---- Khung trục: vẽ lại đúng theo bề rộng thật để chữ không bị co giãn ---- */
  function niceMax(value) {
    if (value <= 4) return 4;
    const power = Math.pow(10, Math.floor(Math.log10(value)));
    return [1, 1.2, 1.6, 2, 2.4, 3.2, 4, 5, 6, 8, 10].map(step => step * power).find(step => step >= value && Number.isInteger(step / 4)) || Math.ceil(value / 4) * 4;
  }

  function plot(options) {
    const { data, height = 220, ticks, max, tickLabel, describe, draw } = options;
    const host = h('div', { class: 'uc-plot', tabindex: '0', role: 'group',
      'aria-label': options.label + '. Dùng phím mũi tên trái, phải để đọc từng cột.' });
    const margin = { top: 16, right: options.right || 12, bottom: 26, left: 40 };
    let width = 0, active = -1, focusLayer, bands = [];

    const center = index => margin.left + (width - margin.left - margin.right) * (index + 0.5) / data.length;
    const y = value => margin.top + (height - margin.top - margin.bottom) * (1 - value / max);

    function select(index, x, top) {
      active = index;
      bands.forEach((band, i) => band.classList.toggle('is-on', i === index));
      focusLayer.replaceChildren();
      if (index < 0) return hideTip();
      if (options.focus) options.focus(focusLayer, index, { center, y, margin, height });
      const box = host.getBoundingClientRect();
      const info = describe(data[index]);
      showTip(x ?? box.left + center(index), top ?? box.top + height / 3, info.title, info.rows);
    }

    function render() {
      const next = Math.round(host.clientWidth);
      if (!next || next === width) return;
      width = next;
      const step = (width - margin.left - margin.right) / data.length;
      const every = Math.ceil(44 / step);
      const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, height, 'aria-hidden': 'true' });
      ticks.forEach(value => svg.append(
        s('line', { class: value ? 'uc-gridline' : 'uc-axis', x1: margin.left, x2: width - margin.right, y1: y(value), y2: y(value) }),
        s('text', { x: margin.left - 8, y: y(value) + 4, 'text-anchor': 'end' }, tickLabel(value))));
      bands = data.map((_row, index) => s('rect', { class: 'uc-band', x: margin.left + step * index, y: margin.top, width: step, height: height - margin.top - margin.bottom, rx: 4 }));
      svg.append(...bands);
      data.forEach((row, index) => {
        if ((data.length - 1 - index) % every === 0) svg.append(s('text', { x: center(index), y: height - 8, 'text-anchor': 'middle' }, options.xLabel(row)));
      });
      draw(svg, { center, y, step, width, height, margin });
      focusLayer = s('g', {});
      svg.append(focusLayer);
      host.replaceChildren(svg);
    }

    host.addEventListener('pointermove', event => {
      const index = Math.floor((event.clientX - host.getBoundingClientRect().left - margin.left) / ((width - margin.left - margin.right) / data.length));
      if (index >= 0 && index < data.length) select(index, event.clientX, event.clientY); else select(-1);
    });
    host.addEventListener('pointerleave', () => select(-1));
    host.addEventListener('blur', () => { if (focusLayer) select(-1); });
    host.addEventListener('keydown', event => {
      const last = data.length - 1;
      const next = { ArrowRight: Math.min(last, active + 1), ArrowLeft: active < 0 ? last : Math.max(0, active - 1), Home: 0, End: last }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      select(next);
    });
    new ResizeObserver(render).observe(host);
    return host;
  }

  /* ---- Cột (một chuỗi hoặc xếp chồng) ---- */
  function columns(options) {
    const { data, series, unit } = options;
    const totals = data.map(row => series.reduce((sum, item) => sum + (row[item.key] || 0), 0));
    if (!data.length || !Math.max(...totals)) return empty(options.emptyText);
    const max = niceMax(Math.max(...totals));
    return plot({
      ...options, max, ticks: [0, 0.25, 0.5, 0.75, 1].map(part => part * max),
      tickLabel: value => (max >= 10000 ? compact : integer).format(value),
      describe: row => ({ title: options.title(row), rows: [
        ...series.map(item => ({ color: item.color, label: item.label, value: format(row[item.key] || 0, unit) })),
        ...(options.extra ? options.extra(row) : [])] }),
      draw(svg, { center, y, step }) {
        const width = Math.min(24, Math.max(3, step * 0.62));
        data.forEach((row, index) => {
          let base = 0;
          const visible = series.filter(item => row[item.key] > 0);
          visible.forEach((item, order) => {
            const last = order === visible.length - 1;
            const bottom = y(base) - (order ? 2 : 0);
            base += row[item.key];
            const top = Math.min(y(base), bottom - 1);
            const x = center(index) - width / 2;
            const radius = last ? Math.min(4, width / 2, bottom - top) : 0;
            svg.append(s('path', { fill: item.color, d: `M${x},${bottom}V${top + radius}q0,${-radius} ${radius},${-radius}H${x + width - radius}q${radius},0 ${radius},${radius}V${bottom}Z` }));
          });
        });
      },
    });
  }

  /* ---- Đường theo thời gian, có thể kèm đường mục tiêu ---- */
  function line(options) {
    const { data, key, color, target, unit = 'percent' } = options;
    const values = data.map(row => row[key]).filter(value => value !== null && value !== undefined);
    if (!values.length) return empty(options.emptyText);
    const max = unit === 'percent' ? 100 : niceMax(Math.max(...values, target || 0));
    const lastIndex = data.reduce((found, row, index) => (row[key] === null || row[key] === undefined ? found : index), -1);
    return plot({
      ...options, max, right: 52, ticks: [0, 0.25, 0.5, 0.75, 1].map(part => part * max),
      tickLabel: value => (unit === 'percent' ? value + '%' : integer.format(value)),
      describe: row => ({ title: options.title(row), rows: [
        { color, label: options.seriesLabel, value: format(row[key], unit) },
        ...(target ? [{ target: true, label: 'Mục tiêu', value: format(target, unit) }] : []),
        ...(options.extra ? options.extra(row) : [])] }),
      focus(layer, index, { center, y, margin, height }) {
        layer.append(s('line', { class: 'uc-cross', x1: center(index), x2: center(index), y1: margin.top, y2: height - margin.bottom }));
        if (data[index][key] !== null) layer.append(s('circle', { class: 'uc-dot', cx: center(index), cy: y(data[index][key]), r: 5, fill: color }));
      },
      draw(svg, { center, y, width, margin }) {
        if (target) svg.append(s('line', { class: 'uc-target', x1: margin.left, x2: width - margin.right, y1: y(target), y2: y(target) }));
        runs(data, key).forEach(run => {
          const path = run.map((index, order) => `${order ? 'L' : 'M'}${center(index)},${y(data[index][key])}`).join('');
          if (run.length > 1) {
            svg.append(s('path', { d: `${path}L${center(run[run.length - 1])},${y(0)}L${center(run[0])},${y(0)}Z`, fill: color, opacity: 0.08 }),
              s('path', { class: 'uc-line', d: path, stroke: color }));
          } else svg.append(s('circle', { class: 'uc-dot', cx: center(run[0]), cy: y(data[run[0]][key]), r: 4, fill: color }));
        });
        const end = data[lastIndex][key];
        svg.append(s('circle', { class: 'uc-dot', cx: center(lastIndex), cy: y(end), r: 5, fill: color }),
          s('text', { class: 'uc-strong', x: center(lastIndex) + 10, y: y(end) + 4 }, format(end, unit)));
        if (target && Math.abs(y(target) - y(end)) > 14) svg.append(s('text', { x: width - margin.right + 4, y: y(target) + 4 }, format(target, unit)));
      },
    });
  }
  // Tháng không có mẫu số thì để hở, không nối qua như thể bằng 0.
  function runs(data, key) {
    const result = [];
    let current = [];
    data.forEach((row, index) => {
      if (row[key] === null || row[key] === undefined) { if (current.length) result.push(current); current = []; }
      else current.push(index);
    });
    if (current.length) result.push(current);
    return result;
  }

  function spark(data, color) {
    const host = h('div', { class: 'uc-spark', 'aria-hidden': 'true' });
    const values = data.map(row => row.value).filter(value => value !== null);
    if (!values.length) return host;
    const top = Math.max(...values), low = Math.min(...values), range = top - low || 1;
    new ResizeObserver(() => {
      const width = host.clientWidth;
      if (!width) return;
      const x = index => 4 + (width - 8) * index / Math.max(1, data.length - 1);
      const y = value => (top === low ? 24 : 42 - (value - low) / range * 36);
      const svg = s('svg', { viewBox: `0 0 ${width} 48`, height: 48 });
      runs(data, 'value').forEach(run => svg.append(s('path', { class: 'uc-line', stroke: 'var(--uc-axis)',
        d: run.map((index, order) => `${order ? 'L' : 'M'}${x(index)},${y(data[index].value)}`).join('') })));
      const last = data.reduce((found, row, index) => (row.value === null ? found : index), 0);
      svg.append(s('circle', { class: 'uc-dot', cx: x(last), cy: y(data[last].value), r: 5, fill: color }));
      host.replaceChildren(svg);
    }).observe(host);
    return host;
  }

  /* ---- Một tổng thể chia phần ---- */
  function segments(parts, options = {}) {
    const total = parts.reduce((sum, part) => sum + part.value, 0);
    if (!total) return empty(options.emptyText);
    const visible = parts.filter(part => part.value > 0);
    const text = visible.map(part => `${part.label}: ${format(part.value)} (${format(part.value * 100 / total, 'percent')})`).join('; ');
    const bar = h('div', { class: 'uc-seg' + (options.thin ? ' uc-seg-thin' : ''), role: 'img', 'aria-label': text }, visible.map(part => {
      const share = part.value * 100 / total;
      const node = h('span', { color: part.color, class: part.dark ? 'is-dark' : null });
      node.style.flex = `${part.value} 1 0`;
      if (!options.thin) node.dataset.label = format(share, 'percent');
      return hover(node, part.label, [{ color: part.color, label: 'số lượng', value: format(part.value) }, { label: 'tỉ trọng', value: format(share, 'percent') }]);
    }));
    if (!options.thin) new ResizeObserver(() => [...bar.children].forEach(node => {
      const fits = node.getBoundingClientRect().width >= node.dataset.label.length * 7 + 16;
      node.textContent = fits ? node.dataset.label : '';
      node.classList.toggle('is-tight', !fits);
    })).observe(bar);
    return bar;
  }

  /* ---- Thanh ngang xếp hạng ---- */
  function bars(rows, options) {
    const max = Math.max(...rows.map(row => row[options.key] || 0), 0);
    if (!max) return empty(options.emptyText);
    const limit = options.limit || 10;
    const list = h('ul', { class: 'uc-rows' });
    const make = row => {
      const value = row[options.key] || 0;
      return h('li', {}, hover(h('div', { class: 'uc-row is-plain' },
        h('div', { class: 'uc-row-name', title: row.name || row.label }, h('span', {}, row.name || row.label)),
        h('div', { class: 'uc-bar' }, value ? h('i', { color: options.color, 'width%': value * 100 / max }) : null),
        h('div', { class: 'uc-row-value' }, format(value, options.unit))), row.name || row.label,
      [{ color: options.color, label: options.valueLabel, value: format(value, options.unit) }, ...(options.extra ? options.extra(row) : [])]));
    };
    list.append(...rows.slice(0, limit).map(make));
    if (rows.length <= limit) return list;
    const button = h('button', { type: 'button', class: 'ui-btn ui-btn-ghost ui-btn-sm uc-more' }, `Xem thêm ${rows.length - limit}`);
    button.addEventListener('click', () => { list.append(...rows.slice(limit).map(make)); button.remove(); });
    return h('div', {}, list, button);
  }

  /* ---- Heatmap: năm bậc một màu, giá trị in trong ô ---- */
  function heatmap(options) {
    const max = Math.max(0, ...options.rows.flatMap(row => row.values));
    if (!max) return empty(options.emptyText);
    const level = value => (value ? Math.min(5, Math.ceil(value / max * 5)) : 0);
    return h('div', {}, h('div', { class: 'uc-scroll' }, h('table', { class: 'uc-heat' },
      h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, ''), options.columns.map(label => h('th', { scope: 'col' }, label)))),
      h('tbody', {}, options.rows.map(row => h('tr', {}, h('th', { scope: 'row', title: row.name }, row.name),
        row.values.map((value, index) => hover(h('td', { 'data-level': level(value) }, value ? (value >= 10000 ? compact : integer).format(value) : ''),
          `${row.name}, ${options.columns[index]}`, [{ label: options.unitLabel, value: format(value) }]))))))),
      h('div', { class: 'uc-heat-key', 'aria-hidden': 'true' }, h('span', {}, 'Ít'),
        [1, 2, 3, 4, 5].map(step => { const box = h('i'); box.style.background = `var(--uc-h${step})`; return box; }), h('span', {}, 'Nhiều')));
  }

  window.uiCharts = { h, format, card, table, legend, empty, columns, line, spark, segments, bars, heatmap, hover };
})();
