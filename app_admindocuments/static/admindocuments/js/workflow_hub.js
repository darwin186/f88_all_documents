/* Bánh nghiệp vụ: rê / focus vào miếng nào thì miếng đó trượt ra và hiện menu cạnh nó. */
(() => {
  const hub = document.querySelector("[data-hub]");
  if (!hub) return;
  const slices = [...hub.querySelectorAll("[data-hub-slice]")];
  const menus = Object.fromEntries([...hub.querySelectorAll("[data-hub-menu]")].map((m) => [m.dataset.hubMenu, m]));
  const core = hub.querySelector("[data-hub-core]");
  const coreSub = hub.querySelector("[data-hub-core-sub]");
  const coreDefault = [core.textContent, coreSub.textContent];
  let active = null;
  let closeTimer;

  const open = (slice) => {
    clearTimeout(closeTimer);
    if (active === slice) return;
    if (active) close(true);
    active = slice;
    slice.classList.add("is-active");
    slice.setAttribute("aria-expanded", "true");
    menus[slice.dataset.hubSlice].hidden = false;
    core.textContent = slice.dataset.l1 || "";
    coreSub.textContent = slice.dataset.l2 || "";
  };
  const close = (now) => {
    const doClose = () => {
      if (!active) return;
      active.classList.remove("is-active");
      active.setAttribute("aria-expanded", "false");
      menus[active.dataset.hubSlice].hidden = true;
      active = null;
      [core.textContent, coreSub.textContent] = coreDefault;
    };
    clearTimeout(closeTimer);
    if (now === true) doClose(); else closeTimer = setTimeout(doClose, 220);
  };

  slices.forEach((slice) => {
    slice.addEventListener("pointerenter", () => open(slice));
    slice.addEventListener("pointerleave", close);
    slice.addEventListener("focus", () => open(slice));
    // Chạm trên màn cảm ứng: lần đầu chỉ mở menu.
    slice.addEventListener("click", (e) => {
      if (slice.classList.contains("is-locked")) { e.preventDefault(); open(slice); return; }
      if (e.pointerType === "touch" && active !== slice) { e.preventDefault(); open(slice); }
    });
    slice.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowRight") {
        e.preventDefault();
        menus[slice.dataset.hubSlice].querySelector("a")?.focus();
      }
    });
  });
  Object.values(menus).forEach((menu) => {
    menu.addEventListener("pointerenter", () => clearTimeout(closeTimer));
    menu.addEventListener("pointerleave", close);
    menu.addEventListener("keydown", (e) => {
      const items = [...menu.querySelectorAll("a")];
      const i = items.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length]?.focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus(); }
      else if (e.key === "Escape") { e.preventDefault(); const s = active; close(true); s?.focus(); }
    });
  });
  hub.addEventListener("focusout", (e) => {
    if (!hub.contains(e.relatedTarget)) close(true);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && active) close(true); });
  hub.addEventListener("pointerleave", close);
})();
