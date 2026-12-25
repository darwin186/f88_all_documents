/* Kệ bưu kiện: hộp quà mở ra kệ, sắp xếp, chọn kiện, xem chi tiết, xác nhận. */
(() => {
  const root = document.querySelector("[data-ps]");
  if (!root) return;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- hộp quà: mở một lần mỗi phiên ---------- */
  const gift = root.querySelector("[data-ps-gift]");
  const seenKey = `ps-opened-${root.dataset.token}`;
  let seen = false;
  try { seen = sessionStorage.getItem(seenKey) === "1"; } catch (_e) { /* chế độ riêng tư */ }
  if (gift && !seen) {
    gift.hidden = false;
    document.body.style.overflow = "hidden";
    const btn = gift.querySelector("[data-ps-gift-open]");
    btn.addEventListener("click", () => {
      try { sessionStorage.setItem(seenKey, "1"); } catch (_e) { /* bỏ qua */ }
      gift.classList.add("is-opening");
      replayDrop();
      setTimeout(() => { gift.hidden = true; document.body.style.overflow = ""; }, reduceMotion ? 0 : 1000);
    }, { once: true });
  }

  const list = root.querySelector("[data-ps-items]");
  const items = [...root.querySelectorAll("[data-ps-item]")];
  // Kiện rơi xuống kệ sau khi hộp mở.
  function replayDrop() {
    if (reduceMotion) return;
    items.forEach((li, i) => { li.style.animation = "none"; li.offsetWidth; li.style.animation = ""; li.style.setProperty("--i", i + 6); });
  }

  /* ---------- sắp xếp trên kệ (FLIP để kiện trượt sang chỗ mới) ---------- */
  const sorters = {
    pending: (a, b) => a.dataset.done - b.dataset.done || b.dataset.received.localeCompare(a.dataset.received),
    newest: (a, b) => b.dataset.received.localeCompare(a.dataset.received),
    oldest: (a, b) => a.dataset.received.localeCompare(b.dataset.received),
    sender: (a, b) => a.dataset.sender.localeCompare(b.dataset.sender, "vi") || a.dataset.done - b.dataset.done,
  };
  const sortBtns = [...root.querySelectorAll("[data-ps-sort]")];
  const applySort = (key, animate) => {
    const before = new Map(items.map((li) => [li, li.getBoundingClientRect()]));
    items.slice().sort(sorters[key]).forEach((li) => list.appendChild(li));
    sortBtns.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.psSort === key)));
    if (!animate || reduceMotion) return;
    items.forEach((li) => {
      const a = before.get(li); const b = li.getBoundingClientRect();
      const dx = a.left - b.left; const dy = a.top - b.top;
      if (!dx && !dy) return;
      li.style.animation = "none";
      li.style.transform = `translate(${dx}px, ${dy}px)`;
      requestAnimationFrame(() => {
        li.classList.add("is-moving"); li.style.transform = "";
        li.addEventListener("transitionend", () => li.classList.remove("is-moving"), { once: true });
      });
    });
  };
  sortBtns.forEach((b) => b.addEventListener("click", () => applySort(b.dataset.psSort, true)));
  applySort("pending", false);

  /* ---------- chọn kiện ---------- */
  const checks = [...root.querySelectorAll("[data-ps-check]")];
  const all = root.querySelector("[data-ps-all]");
  const count = root.querySelector("[data-ps-count]");
  const submit = root.querySelector("[data-ps-submit]");
  const sync = () => {
    const n = checks.filter((c) => c.checked).length;
    checks.forEach((c) => c.closest("[data-ps-item]").classList.toggle("is-picked", c.checked));
    if (count) count.textContent = n;
    if (all) { all.checked = n === checks.length; all.indeterminate = n > 0 && n < checks.length; }
    if (submit) { submit.disabled = n === 0; submit.textContent = n > 1 ? `Xác nhận đã nhận ${n} kiện` : "Xác nhận đã nhận"; }
  };
  checks.forEach((c) => c.addEventListener("change", sync));
  all?.addEventListener("change", () => { checks.forEach((c) => { c.checked = all.checked; }); sync(); });
  sync();

  /* ---------- xác nhận ---------- */
  const form = root.querySelector("[data-ps-form]");
  if (form) {
    const proxy = form.querySelector("[data-ps-proxy]");
    const proxyName = form.querySelector("input[name=actual_receiver_name]");
    form.querySelectorAll("input[name=claim_mode]").forEach((r) => r.addEventListener("change", () => {
      const on = form.querySelector("input[name=claim_mode]:checked").value === "proxy";
      proxy.hidden = !on; proxyName.required = on;
      if (on) proxyName.focus();
    }));
    form.addEventListener("submit", (e) => {
      const n = checks.filter((c) => c.checked).length;
      if (!n) { e.preventDefault(); return; }
      if (proxyName.required && !proxyName.value.trim()) { e.preventDefault(); proxyName.focus(); return; }
      if (!window.confirm(`Bạn đã nhận trực tiếp ${n} kiện từ lễ tân?`)) { e.preventDefault(); return; }
      form.querySelector("[data-ps-confirmed]").disabled = false;
      if (submit) submit.disabled = true;
    });
    // Nhận nhanh một kiện: chỉ chọn kiện đó rồi gửi.
    root.querySelectorAll("[data-ps-quick]").forEach((btn) => btn.addEventListener("click", () => {
      const mine = btn.closest("[data-ps-item]").querySelector("[data-ps-check]");
      const previous = checks.map((c) => c.checked);
      checks.forEach((c) => { c.checked = c === mine; });
      sync();
      submit.click();
      // Bị huỷ (bấm Cancel hoặc thiếu tên nhận hộ) thì trả lại lựa chọn cũ.
      if (form.querySelector("[data-ps-confirmed]").disabled) {
        checks.forEach((c, i) => { c.checked = previous[i]; });
        sync();
      }
    }));
  }

  /* ---------- chi tiết kiện ---------- */
  const dialog = document.querySelector("[data-ps-detail]");
  const body = document.querySelector("[data-ps-detail-body]");
  root.querySelectorAll("[data-ps-open]").forEach((btn) => btn.addEventListener("click", () => {
    const src = btn.closest("[data-ps-item]").querySelector("[data-ps-detail-src]");
    body.innerHTML = src.innerHTML;
    body.querySelectorAll("img[data-src]").forEach((img) => { img.src = img.dataset.src; });
    dialog.showModal();
  }));
  document.querySelector("[data-ps-detail-close]")?.addEventListener("click", () => dialog.close());
  dialog?.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
})();
