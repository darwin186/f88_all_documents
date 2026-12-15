(() => {
  const items = [...document.querySelectorAll("[data-mro-item]")];
  const search = document.querySelector("[data-mro-search]");
  const none = document.querySelector("[data-mro-none]");
  const filters = [...document.querySelectorAll("[data-mro-filter]")];
  let state = "all";

  const count = (key, n) => { const el = document.querySelector(`[data-mro-count="${key}"]`); if (el) el.textContent = n; };
  count("all", items.length);
  count("on", items.filter((li) => li.dataset.state === "on").length);
  count("off", items.filter((li) => li.dataset.state === "off").length);

  const apply = () => {
    const q = (search?.value || "").trim().toLowerCase();
    let shown = 0;
    items.forEach((li) => {
      const ok = (state === "all" || li.dataset.state === state) && (!q || li.dataset.text.includes(q));
      li.hidden = !ok;
      if (ok) shown += 1;
    });
    if (none) none.hidden = shown > 0 || !items.length;
  };
  search?.addEventListener("input", apply);
  filters.forEach((btn) => btn.addEventListener("click", () => {
    state = btn.dataset.mroFilter;
    filters.forEach((b) => b.classList.toggle("is-on", b === btn));
    apply();
  }));

  const form = document.querySelector("[data-mro-form]");
  if (!form) return;
  const desc = form.querySelector("textarea");
  const chars = form.querySelector("[data-mro-chars]");
  const max = Number(desc?.getAttribute("maxlength")) || 2000;
  const updateChars = () => { if (chars && desc) chars.textContent = `${desc.value.length}/${max}`; };
  const preview = form.querySelector("[data-mro-preview]");
  const updatePreview = () => {
    if (!preview || !desc) return;
    const text = desc.value.trim();
    preview.textContent = text || preview.dataset.empty;
    preview.classList.toggle("is-empty", !text);
  };
  desc?.addEventListener("input", () => { updateChars(); updatePreview(); });
  updateChars();
  updatePreview();

  const order = form.querySelector("input[name=sort_order]");
  form.querySelectorAll("[data-mro-step]").forEach((btn) => btn.addEventListener("click", () => {
    if (!order) return;
    order.value = Math.max(0, (Number(order.value) || 0) + Number(btn.dataset.mroStep));
    order.dispatchEvent(new Event("input", { bubbles: true }));
  }));

  const active = form.querySelector("input[name=is_active]");
  const activeText = form.querySelector("[data-mro-active-text]");
  const updateActive = () => { if (activeText && active) activeText.textContent = active.checked ? "Đang sử dụng" : "Ngừng sử dụng"; };
  active?.addEventListener("change", updateActive);
  updateActive();

  const snap = () => JSON.stringify([...new FormData(form)].filter(([k]) => k !== "csrfmiddlewaretoken"));
  const initial = snap();
  const dirtyTag = form.querySelector("[data-mro-dirty]");
  let submitting = false;
  const isDirty = () => !submitting && snap() !== initial;
  const refresh = () => { if (dirtyTag) dirtyTag.hidden = !isDirty(); };
  form.addEventListener("input", refresh);
  form.addEventListener("change", refresh);
  form.addEventListener("submit", () => {
    submitting = true;
    const btn = form.querySelector("[data-mro-submit]");
    if (btn) { btn.disabled = true; btn.textContent = "Đang lưu…"; }
  });
  window.addEventListener("beforeunload", (e) => { if (isDirty()) { e.preventDefault(); e.returnValue = ""; } });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); form.requestSubmit(); }
  });
  if (form.querySelector(".has-error")) form.querySelector(".has-error input, .has-error textarea")?.focus();
})();
