/* Nhập danh mục sản phẩm: bảng sửa trực tiếp, dán từ Excel, kiểm tra trên server, lưu. */
(() => {
  const root = document.querySelector("[data-pi]");
  if (!root) return;
  const columns = JSON.parse(document.getElementById("pi-columns").textContent);
  const fields = columns.map((c) => c.key);
  const labels = Object.fromEntries(columns.map((c) => [c.key, c.label]));
  const maxRows = Number(root.dataset.maxRows) || 500;
  const csrf = root.querySelector("input[name=csrfmiddlewaretoken]").value;
  const body = root.querySelector("[data-pi-body]");
  const empty = root.querySelector("[data-pi-empty]");
  const alerts = root.querySelector("[data-pi-alerts]");
  const busy = root.querySelector("[data-pi-busy]");
  const commitBtn = root.querySelector("[data-pi-commit]");
  const ack = root.querySelector("[data-pi-ack]");
  const ackWrap = root.querySelector("[data-pi-ack-wrap]");
  const footerMsg = root.querySelector("[data-pi-footer-msg]");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  let rows = [];        // [{code, name, status, note, source_row}]
  let results = [];     // kết quả kiểm tra cùng thứ tự
  let summary = { total: 0, ok: 0, warn: 0, error: 0 };
  let filter = "all";
  let seq = 0;          // chống trả lời cũ ghi đè trả lời mới
  let dirty = false;    // đã sửa sau lần kiểm tra cuối

  const blank = () => Object.fromEntries([...fields.map((f) => [f, ""]), ["source_row", null]]);
  const isBlank = (r) => fields.every((f) => !String(r[f] || "").trim());

  /* ---------- vẽ bảng ---------- */
  const cellInput = (f, value) => {
    const multi = f === "note";
    const attrs = `data-f="${f}" aria-label="${esc(labels[f])}" spellcheck="false" autocomplete="off"`;
    if (f === "status") return `<input type="text" list="pi-status-options" ${attrs} value="${esc(value)}" placeholder="Đang dùng">`;
    if (multi) return `<textarea rows="1" ${attrs}>${esc(value)}</textarea>`;
    return `<input type="text" ${attrs} value="${esc(value)}"${f === "code" ? ' class="pp-mono"' : ""}>`;
  };
  const render = () => {
    body.innerHTML = rows.map((r, i) => `<tr data-i="${i}">
      <td class="pi-num"><span>${i + 1}</span>${r.source_row ? `<small title="Dòng trong file Excel">Excel ${r.source_row}</small>` : ""}</td>
      ${fields.map((f) => `<td class="pi-cell pi-col-${f}">${cellInput(f, r[f])}</td>`).join("")}
      <td class="pi-col-result" data-result></td>
      <td class="pi-del"><button type="button" class="pi-x" data-pi-remove aria-label="Xoá dòng ${i + 1}">×</button></td>
    </tr>`).join("");
    empty.hidden = rows.length > 0;
    paintResults();
  };

  const msgList = (res, kind) => Object.entries(res[kind] || {}).flatMap(([f, list]) => list.map((m) => `<li class="is-${kind}"><b>${esc(labels[f] || f)}:</b> ${esc(m)}</li>`));
  const paintResults = () => {
    [...body.rows].forEach((tr) => {
      const i = Number(tr.dataset.i);
      const res = results[i];
      const cell = tr.querySelector("[data-result]");
      tr.querySelectorAll("[data-f]").forEach((el) => {
        const f = el.dataset.f;
        el.closest("td").dataset.state = res?.errors?.[f] ? "error" : res?.warnings?.[f] ? "warn" : "";
        const tip = [...(res?.errors?.[f] || []), ...(res?.warnings?.[f] || []), ...(res?.info?.[f] || [])].join("\n");
        if (tip) el.title = tip; else el.removeAttribute("title");
      });
      const state = !res || dirty ? "pending" : res.state;
      tr.dataset.state = state;
      if (state === "pending") { cell.innerHTML = `<span class="pi-tag is-pending">Chưa kiểm tra</span>`; }
      else if (state === "empty") { cell.innerHTML = `<span class="pi-tag is-pending">Trống</span>`; }
      else {
        const items = [...msgList(res, "errors"), ...msgList(res, "warnings"), ...msgList(res, "info")];
        const tag = { ok: ["is-ok", "Hợp lệ"], warn: ["is-warn", "Cảnh báo"], error: ["is-error", "Lỗi"] }[state];
        cell.innerHTML = `<span class="pi-tag ${tag[0]}">${tag[1]}</span>${items.length ? `<ul>${items.join("")}</ul>` : ""}`;
      }
      tr.hidden = filter !== "all" && state !== filter;
    });
    Object.entries(summary).forEach(([k, n]) => { const el = root.querySelector(`[data-pi-count="${k}"]`); if (el) el.textContent = n; });
    updateFooter();
  };

  const updateFooter = () => {
    const pending = dirty || results.length !== rows.length;
    ackWrap.hidden = !summary.warn || pending;
    root.querySelector("[data-pi-ack-count]").textContent = summary.warn;
    let msg = "";
    if (!rows.length || !summary.total) msg = "";
    else if (pending) msg = "Đang kiểm tra…";
    else if (summary.error) msg = `Còn ${summary.error} dòng lỗi`;
    else if (summary.warn && !ack.checked) msg = "";
    footerMsg.textContent = msg;
    footerMsg.dataset.tone = summary.error ? "bad" : "";
    const ready = !pending && summary.total > 0 && !summary.error && (!summary.warn || ack.checked);
    commitBtn.disabled = !ready;
    commitBtn.textContent = summary.total ? `Lưu ${summary.total} sản phẩm` : "Lưu vào danh mục";
  };

  const showAlerts = (errors = [], notices = [], info = "") => {
    alerts.innerHTML = [
      ...errors.map((m) => `<div class="pp-error pi-alert">${esc(m)}</div>`),
      ...notices.map((m) => `<div class="pp-note pi-alert"><p>${esc(m)}</p></div>`),
      info ? `<div class="pp-code-msg pi-alert" data-tone="ok">${esc(info)}</div>` : "",
    ].join("");
  };

  /* ---------- gọi server ---------- */
  const post = async (url, payload, isForm) => {
    const res = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, Accept: "application/json", ...(isForm ? {} : { "Content-Type": "application/json" }) },
      body: isForm ? payload : JSON.stringify(payload),
    });
    let data = {};
    try { data = await res.json(); } catch (_e) { data = { error: `Lỗi máy chủ (${res.status}). Thử lại.` }; }
    return { ok: res.ok, status: res.status, data };
  };
  const take = (data) => {
    if (Array.isArray(data.results) && data.results.length === rows.length) {
      results = data.results; summary = data.summary; dirty = false;
    }
  };
  const validate = async () => {
    const mine = ++seq;
    busy.hidden = false;
    try {
      const { ok, data } = await post(root.dataset.validateUrl, { rows });
      if (mine !== seq) return;
      if (!ok) { showAlerts([data.error || "Không kiểm tra được."]); return; }
      take(data); paintResults();
    } catch (_e) {
      if (mine === seq) showAlerts(["Mất kết nối khi kiểm tra. Sửa một ô bất kỳ để thử lại."]);
    } finally { if (mine === seq) busy.hidden = true; }
  };
  let timer;
  const schedule = () => { dirty = true; updateFooter(); clearTimeout(timer); timer = setTimeout(validate, 450); };

  const setRows = (next) => {
    rows = next.slice(0, maxRows);
    results = []; summary = { total: 0, ok: 0, warn: 0, error: 0 }; dirty = true;
    render();
    if (rows.length) validate(); else updateFooter();
  };

  /* ---------- tải file ---------- */
  const fileInput = root.querySelector("[data-pi-file]");
  const drop = root.querySelector("[data-pi-drop]");
  const upload = async (file) => {
    if (!file) return;
    if (rows.some((r) => !isBlank(r)) && !window.confirm("Bảng đang có dữ liệu. Thay bằng nội dung file mới?")) return;
    const form = new FormData(); form.append("file", file);
    drop.classList.add("is-busy"); busy.hidden = false;
    try {
      const { ok, data } = await post(root.dataset.parseUrl, form, true);
      if (!ok) { showAlerts([data.error || "Không đọc được file."]); return; }
      seq += 1;
      rows = data.rows; results = data.results; summary = data.summary; dirty = false;
      render();
      const info = data.rows.length ? `Đã đọc ${data.rows.length} dòng từ “${data.filename}”.` : "";
      showAlerts(data.template_errors, data.notices, data.template_errors.length ? "" : info);
    } catch (_e) { showAlerts(["Mất kết nối khi tải file. Thử lại."]); }
    finally { drop.classList.remove("is-busy"); busy.hidden = true; fileInput.value = ""; }
  };
  fileInput.addEventListener("change", () => upload(fileInput.files[0]));
  ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("is-over"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("is-over"); }));
  drop.addEventListener("drop", (e) => upload(e.dataTransfer.files[0]));

  /* ---------- sửa trong bảng ---------- */
  body.addEventListener("input", (e) => {
    const el = e.target.closest("[data-f]");
    if (!el) return;
    rows[Number(el.closest("tr").dataset.i)][el.dataset.f] = el.value;
    schedule();
  });
  body.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-pi-remove]");
    if (!btn) return;
    rows.splice(Number(btn.closest("tr").dataset.i), 1);
    results = []; render(); schedule();
  });

  // Dán nhiều ô từ Excel: trải ra từ ô đang đứng, tự thêm dòng.
  body.addEventListener("paste", (e) => {
    const el = e.target.closest("[data-f]");
    const text = e.clipboardData?.getData("text/plain") || "";
    if (!el || (!text.includes("\t") && !text.includes("\n"))) return;
    e.preventDefault();
    const grid = parseClipboard(text);
    if (!grid.length) return;
    // Bỏ dòng tiêu đề nếu người dùng chép cả tiêu đề.
    if (grid[0].some((v) => /^(mã|tên)\s/i.test(v.trim()))) grid.shift();
    const startRow = Number(el.closest("tr").dataset.i);
    const startCol = fields.indexOf(el.dataset.f);
    grid.forEach((line, r) => {
      const at = startRow + r;
      if (at >= maxRows) return;
      while (rows.length <= at) rows.push(blank());
      line.forEach((v, c) => { const f = fields[startCol + c]; if (f) rows[at][f] = v.trim(); });
    });
    if (startRow + grid.length > maxRows) showAlerts([`Chỉ nhận tối đa ${maxRows} dòng; phần dư đã bỏ.`]);
    results = []; render(); schedule();
  });
  const parseClipboard = (text) => {
    // TSV của Excel: ô có xuống dòng được bọc trong "…".
    const out = []; let row = []; let cell = ""; let quoted = false;
    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (quoted) {
        if (ch === '"' && text[i + 1] === '"') { cell += '"'; i += 1; }
        else if (ch === '"') quoted = false;
        else cell += ch;
      } else if (ch === '"' && cell === "") quoted = true;
      else if (ch === "\t") { row.push(cell); cell = ""; }
      else if (ch === "\n" || ch === "\r") {
        if (ch === "\r" && text[i + 1] === "\n") i += 1;
        row.push(cell); out.push(row); row = []; cell = "";
      } else cell += ch;
    }
    if (cell || row.length) { row.push(cell); out.push(row); }
    return out.filter((r) => r.some((v) => v.trim()));
  };

  // Enter / mũi tên lên xuống: di chuyển giữa các dòng như bảng tính.
  body.addEventListener("keydown", (e) => {
    const el = e.target.closest("[data-f]");
    if (!el) return;
    const isArea = el.tagName === "TEXTAREA";
    const down = (e.key === "Enter" && !e.shiftKey && !(isArea && e.altKey)) || (e.key === "ArrowDown" && !isArea);
    const up = e.key === "ArrowUp" && !isArea;
    if (!down && !up) return;
    e.preventDefault();
    const i = Number(el.closest("tr").dataset.i) + (down ? 1 : -1);
    if (i < 0) return;
    if (i >= rows.length) { if (!down || rows.length >= maxRows) return; rows.push(blank()); render(); }
    body.querySelector(`tr[data-i="${i}"] [data-f="${el.dataset.f}"]`)?.focus();
  });

  root.querySelector("[data-pi-add]").addEventListener("click", () => {
    if (rows.length >= maxRows) return;
    rows.push(blank()); render(); updateFooter();
    body.querySelector(`tr[data-i="${rows.length - 1}"] [data-f="code"]`)?.focus();
  });
  root.querySelector("[data-pi-clear]").addEventListener("click", () => {
    if (rows.length && !window.confirm("Xoá toàn bộ dữ liệu trong bảng?")) return;
    showAlerts(); setRows(Array.from({ length: 5 }, blank));
  });
  root.querySelectorAll("[data-pi-filter]").forEach((b) => b.addEventListener("click", () => {
    filter = b.dataset.piFilter;
    root.querySelectorAll("[data-pi-filter]").forEach((x) => x.classList.toggle("is-on", x === b));
    paintResults();
  }));
  ack.addEventListener("change", updateFooter);

  /* ---------- lưu ---------- */
  commitBtn.addEventListener("click", async () => {
    commitBtn.disabled = true; busy.hidden = false;
    try {
      const { ok, data } = await post(root.dataset.commitUrl, { rows, accept_warnings: ack.checked });
      if (ok && data.redirect) { window.onbeforeunload = null; location.assign(data.redirect); return; }
      take(data); paintResults();
      showAlerts([data.error || "Không lưu được."]);
    } catch (_e) { showAlerts(["Mất kết nối khi lưu. Chưa có gì được lưu, thử lại."]); }
    finally { busy.hidden = true; updateFooter(); }
  });
  window.onbeforeunload = () => (rows.some((r) => !isBlank(r)) ? "" : undefined);

  setRows(Array.from({ length: 5 }, blank));
})();
