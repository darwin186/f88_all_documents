// Master Data · Danh bạ Gapo: tab, vùng kéo thả upload, xác nhận thao tác.
// Chỉ giao diện: các form POST (CSRF, action, batch_id) giữ nguyên như trước.
document.addEventListener("DOMContentLoaded", () => {
  const root = document.querySelector("[data-gapo-directory]");
  if (!root) return;

  // ── Tabs (nhớ theo hash để link #shop-manager-enrichment vẫn mở đúng tab) ──
  const tabs = [...root.querySelectorAll("[data-gd-tab]")];
  const hashTab = {"#shop-manager-enrichment": "managers", "#history": "history", "#recipients": "recipients"};
  const showTab = name => {
    tabs.forEach(tab => tab.setAttribute("aria-selected", String(tab.dataset.gdTab === name)));
    root.querySelectorAll("[data-gd-panel]").forEach(panel => { panel.hidden = panel.dataset.gdPanel !== name; });
  };
  tabs.forEach(tab => tab.addEventListener("click", () => {
    showTab(tab.dataset.gdTab);
    const hash = Object.keys(hashTab).find(key => hashTab[key] === tab.dataset.gdTab);
    history.replaceState(null, "", hash);
  }));
  root.addEventListener("keydown", event => {
    if (!event.target.matches("[data-gd-tab]") || !["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    const index = tabs.indexOf(event.target) + (event.key === "ArrowRight" ? 1 : -1);
    const next = tabs[(index + tabs.length) % tabs.length];
    next.focus();
    next.click();
  });
  showTab(hashTab[location.hash] || root.dataset.initialTab || "recipients");

  // ── Upload: mở/đóng + kéo thả ──
  const upload = root.querySelector("[data-gd-upload]");
  const toggle = root.querySelector("[data-gd-upload-toggle]");
  const drop = root.querySelector("[data-gd-drop]");
  const input = drop?.querySelector('input[type="file"]');
  const text = root.querySelector("[data-gd-drop-text]");
  const submit = root.querySelector("[data-gd-upload-submit]");
  const setUpload = open => {
    upload.hidden = !open;
    toggle?.setAttribute("aria-expanded", String(open));
    if (open) upload.scrollIntoView({block: "nearest", behavior: "smooth"});
  };
  toggle?.addEventListener("click", () => setUpload(upload.hidden));
  root.querySelector("[data-gd-upload-cancel]")?.addEventListener("click", () => setUpload(false));
  const showFile = () => {
    const file = input?.files?.[0];
    drop.classList.toggle("has-file", !!file);
    if (submit) submit.disabled = !file;
    if (!text) return;
    if (file) {
      text.replaceChildren(Object.assign(document.createElement("strong"), {textContent: file.name}),
        ` · ${(file.size / 1024 / 1024).toFixed(2)} MB · bấm để đổi file`);
    } else {
      text.innerHTML = "<strong>Kéo thả file Excel vào đây</strong> hoặc bấm để chọn";
    }
  };
  input?.addEventListener("change", showFile);
  ["dragenter", "dragover"].forEach(type => drop?.addEventListener(type, () => drop.classList.add("is-over")));
  ["dragleave", "drop"].forEach(type => drop?.addEventListener(type, () => drop.classList.remove("is-over")));
  if (input) showFile();

  // ── Xác nhận + trạng thái đang xử lý cho các form POST ──
  root.querySelectorAll("form[method='post']").forEach(form => form.addEventListener("submit", event => {
    const message = form.dataset.gdConfirm;
    if (message && !window.confirm(message)) { event.preventDefault(); return; }
    const button = event.submitter || form.querySelector("[type='submit']");
    if (button?.dataset.gdBusy) {
      // Chặn bấm lặp nhưng vẫn gửi đi (disable sau khi form đã được gửi).
      setTimeout(() => { button.disabled = true; button.textContent = button.dataset.gdBusy; }, 0);
    }
  }));
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });

  // ── Thanh tỉ lệ đang hoạt động ──
  root.querySelectorAll("[data-gd-meter]").forEach(bar => {
    const total = Number(bar.dataset.total) || 0;
    const value = Number(bar.dataset.value) || 0;
    requestAnimationFrame(() => { bar.style.width = `${total ? Math.min(100, (value / total) * 100) : 0}%`; });
  });
});
