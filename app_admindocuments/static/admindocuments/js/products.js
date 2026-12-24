(() => {
  const debounce = (fn, ms = 250) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
  const getJSON = async (url, params) => {
    const res = await fetch(`${url}?${new URLSearchParams(params)}`, { credentials: "same-origin", headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error(res.status);
    return res.json();
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* Thanh menu cố định có thể xuống hai hàng: đẩy nội dung xuống đúng chiều cao thật. */
  const nav = document.querySelector(".adm-top-nav");
  if (nav) {
    const syncNav = () => document.documentElement.style.setProperty("--adm-nav-offset", `${Math.ceil(nav.getBoundingClientRect().height) + 16}px`);
    syncNav();
    new ResizeObserver(syncNav).observe(nav);
  }

  /* ---- Danh sách sản phẩm: tìm + lọc ---- */
  const items = [...document.querySelectorAll("[data-pp-item]")];
  if (document.querySelector("[data-pp-search]")) {
    const search = document.querySelector("[data-pp-search]");
    const none = document.querySelector("[data-pp-none]");
    const filters = [...document.querySelectorAll("[data-pp-filter]")];
    let state = "all";
    const setCount = (k, n) => { const el = document.querySelector(`[data-pp-count="${k}"]`); if (el) el.textContent = n; };
    setCount("all", items.length);
    setCount("on", items.filter((i) => i.dataset.state === "on").length);
    setCount("off", items.filter((i) => i.dataset.state === "off").length);
    setCount("deleted", items.filter((i) => i.dataset.state === "deleted").length);
    const fold = (s) => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/g, "d");
    const apply = () => {
      const q = fold((search?.value || "").trim());
      let shown = 0;
      items.forEach((li) => {
        const ok = (state === "all" || li.dataset.state === state) && (!q || fold(li.dataset.text).includes(q));
        li.hidden = !ok; if (ok) shown += 1;
      });
      if (none) none.hidden = shown > 0 || !items.length;
    };
    search?.addEventListener("input", apply);
    filters.forEach((b) => b.addEventListener("click", () => { state = b.dataset.ppFilter; filters.forEach((x) => x.classList.toggle("is-on", x === b)); apply(); }));
    apply();
  }

  /* ---- Form sản phẩm: kiểm tra mã + tên ngay khi gõ ---- */
  const pform = document.querySelector("[data-pp-product-form]");
  if (pform) {
    const code = pform.querySelector("[data-pp-code]");
    const name = pform.querySelector("input[name=name]");
    const codeMsg = pform.querySelector("[data-pp-code-msg]");
    const nameMsg = pform.querySelector("[data-pp-name-msg]");
    const confirm = pform.querySelector("[data-pp-confirm]");
    const url = pform.dataset.checkUrl;
    const exclude = pform.dataset.exclude || "";
    const say = (el, tone, html) => { el.dataset.tone = tone || ""; el.innerHTML = html || ""; };
    const run = debounce(async () => {
      try {
        const r = await getJSON(url, { code: code.value, name: name.value, exclude });
        if (r.status === "empty") say(codeMsg);
        else if (r.status === "ok") say(codeMsg, "ok", r.changed ? `✓ Sẽ lưu thành <b>${esc(r.code)}</b>` : "✓ Mã hợp lệ, chưa bị dùng");
        else say(codeMsg, "bad", esc(r.message));
        const sim = r.similar || [];
        if (sim.length) {
          say(nameMsg, "warn", `Đã có tên gần giống: ${sim.map((p) => `<b>${esc(p.code)}</b> ${esc(p.name)}`).join("; ")}`);
          if (confirm) confirm.hidden = false;
        } else {
          say(nameMsg);
          if (confirm) { confirm.hidden = true; confirm.querySelector("input").checked = false; }
        }
      } catch (_e) { /* giữ kiểm tra phía server */ }
    });
    code.addEventListener("input", run);
    name?.addEventListener("input", run);
  }

  /* ---- Bấm sản phẩm: sổ xuống tại chỗ ---- */
  const toggles = [...document.querySelectorAll("[data-pp-toggle]")];
  const dropOf = (t) => document.getElementById(t.getAttribute("aria-controls"));
  const setOpen = (t, open) => { t.setAttribute("aria-expanded", String(open)); dropOf(t).hidden = !open; };
  toggles.forEach((t) => {
    t.addEventListener("click", async (e) => {
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      if (t.getAttribute("aria-busy") === "true") return;
      const base = document.querySelector("[data-pp-base]")?.dataset.ppBase || location.pathname;
      if (t.getAttribute("aria-expanded") === "true") { setOpen(t, false); history.replaceState(null, "", base); return; }
      const drop = dropOf(t);
      if (!("ready" in drop.dataset)) {
        t.setAttribute("aria-busy", "true");
        try {
          const res = await fetch(t.dataset.panelUrl, { credentials: "same-origin" });
          if (!res.ok || res.redirected) throw new Error(res.status);
          drop.innerHTML = await res.text();
          drop.dataset.ready = "";
        } catch (_e) { location.assign(t.href); return; } finally { t.removeAttribute("aria-busy"); }
      }
      toggles.forEach((o) => { if (o !== t) setOpen(o, false); });
      setOpen(t, true);
      history.replaceState(null, "", t.getAttribute("href"));
    });
    t.addEventListener("keydown", (e) => { if (e.key === " ") { e.preventDefault(); t.click(); } });
  });

  /* ---- Popup thêm / sửa sản phẩm ---- */
  const dialog = document.querySelector("[data-pp-dialog]");
  if (dialog) {
    const show = () => { if (!dialog.open) dialog.showModal(); dialog.querySelector("[data-pp-code]")?.focus(); };
    document.querySelector("[data-pp-create]")?.addEventListener("click", (e) => {
      // Popup đang chứa form sửa / form báo lỗi: tải lại để có form trống.
      if ("loaded" in dialog.dataset || e.ctrlKey || e.metaKey) return;
      e.preventDefault(); show();
    });
    dialog.querySelectorAll("[data-pp-dialog-close]").forEach((b) => b.addEventListener("click", () => dialog.close()));
    dialog.addEventListener("close", () => {
      const t = toggles.find((x) => x.getAttribute("aria-expanded") === "true");
      history.replaceState(null, "", t ? t.getAttribute("href") : location.pathname);
    });
    if ("open" in dialog.dataset) show();
  }

  /* ---- Hộp chọn lý do xóa ---- */
  const delDialog = document.querySelector("[data-pp-delete-dialog]");
  if (delDialog) {
    const note = delDialog.querySelector("textarea");
    document.querySelectorAll("[data-pp-delete-open]").forEach((b) => b.addEventListener("click", () => delDialog.showModal()));
    delDialog.querySelector("[data-pp-delete-close]").addEventListener("click", () => delDialog.close());
    delDialog.addEventListener("change", (e) => {
      if (e.target.name !== "reason") return;
      note.required = e.target.value === "other";
      delDialog.querySelector("[data-pp-note-req]").hidden = !note.required;
    });
  }

  /* menu Thêm văn bản: đóng khi bấm ra ngoài */
  document.addEventListener("click", (e) => {
    document.querySelectorAll("[data-pp-menu][open]").forEach((m) => { if (!m.contains(e.target)) m.open = false; });
  });

  /* ---- Form văn bản sản phẩm ---- */
  const dform = document.querySelector("[data-pp-doc-form]");
  if (!dform) return;
  const editing = dform.dataset.editing === "1";
  const allowed = JSON.parse(document.getElementById("pp-allowed-parents")?.textContent || "{}");
  const kinds = [...dform.querySelectorAll("[data-pp-kind]")];
  const product = dform.querySelector("select[name=product]");
  const parent = dform.querySelector("[data-pp-parent]");
  const parentHelp = dform.querySelector("[data-pp-parent-help]");
  const seq = dform.querySelector("[data-pp-sequence]");
  const numberEl = dform.querySelector("[data-pp-number]");
  const takenEl = dform.querySelector("[data-pp-number-taken]");
  const parentOptions = [...parent.options].filter((o) => o.value).map((o) => ({ el: o, product: o.dataset.product, kind: o.dataset.kind }));
  const kind = () => kinds.find((k) => k.checked)?.value || "new";
  const isRoot = (k) => k === "new" || k === "reissue";

  const sync = () => {
    const k = kind();
    const okKinds = allowed[k] || [];
    dform.querySelectorAll("[data-pp-when]").forEach((el) => {
      const w = el.dataset.ppWhen;
      el.hidden = w === "parent" ? !okKinds.length : w === "sequence" ? isRoot(k) : w === "root" ? !isRoot(k) : false;
    });
    if (!editing) {
      let keep = false;
      parentOptions.forEach((o) => {
        const show = okKinds.includes(o.kind) && (!product.value || o.product === product.value);
        o.el.hidden = !show; o.el.disabled = !show;
        if (show && o.el.selected) keep = true;
      });
      if (!keep) parent.value = "";
      if (!parent.value) {
        const visible = parentOptions.filter((o) => !o.el.disabled);
        if (visible.length) parent.value = visible[visible.length - 1].el.value;
      }
      window.uiSelect?.refresh?.(parent);
      const count = parentOptions.filter((o) => !o.el.disabled).length;
      if (parentHelp) parentHelp.textContent = okKinds.length && !count ? "Chưa có văn bản gốc phù hợp." : "";
    }
    refreshNumber();
  };

  const refreshNumber = debounce(async () => {
    if (editing || isRoot(kind())) return;
    if (!product.value || !parent.value) {
      numberEl.textContent = "Chọn sản phẩm và văn bản gốc"; numberEl.className = "pp-number-value is-empty"; takenEl.hidden = true; return;
    }
    try {
      const r = await getJSON(dform.dataset.nextUrl, { kind: kind(), product: product.value, parent: parent.value, sequence: seq.value });
      numberEl.textContent = r.number || "—";
      numberEl.className = `pp-number-value${r.taken ? " is-taken" : ""}`;
      takenEl.hidden = !r.taken;
    } catch (_e) { /* server sẽ kiểm tra khi lưu */ }
  }, 150);

  kinds.forEach((k) => k.addEventListener("change", sync));
  product?.addEventListener("change", sync);
  parent?.addEventListener("change", refreshNumber);
  seq?.addEventListener("input", refreshNumber);
  sync();

  /* Cho biết đang sửa hay đã có thay đổi chưa lưu; rời trang khi chưa lưu thì hỏi lại. */
  const stateEl = document.querySelector("[data-pp-edit-state]");
  const discard = dform.querySelector("[data-pp-discard]");
  const idleText = editing ? "Đang sửa" : "Đang thêm";
  const failed = stateEl.hasAttribute("data-dirty");
  const snapshot = () => JSON.stringify([...new FormData(dform)].map(([k, v]) => [k, v instanceof File ? `${v.name}|${v.size}` : v]));
  const initial = snapshot();
  let leaving = false;
  const isDirty = () => failed || snapshot() !== initial;
  const showState = () => {
    const dirty = isDirty();
    stateEl.toggleAttribute("data-dirty", dirty);
    const text = dirty ? "Chưa lưu" : idleText;
    if (stateEl.textContent !== text) stateEl.textContent = text;
    discard.textContent = dirty ? "Bỏ thay đổi" : "Quay lại";
  };
  ["input", "change"].forEach((e) => dform.addEventListener(e, () => setTimeout(showState)));
  document.addEventListener("submit", () => { leaving = true; });
  discard.addEventListener("click", (e) => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey) leaving = true; });
  window.addEventListener("pageshow", () => { leaving = false; });
  window.addEventListener("beforeunload", (e) => { if (!leaving && isDirty()) e.preventDefault(); });
})();
