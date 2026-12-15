document.addEventListener("DOMContentLoaded", () => {
  const config = document.querySelector("[data-remind-config]");
  const dialog = document.querySelector("[data-reminder-check-dialog]");
  if (!config || !dialog) return;
  const content = dialog.querySelector("[data-reminder-check-content]");
  const errorBox = dialog.querySelector("[data-reminder-check-error]");
  const confirmButton = dialog.querySelector("[data-reminder-confirm]");
  const selectAll = document.querySelector("[data-remind-select-all]");
  const selectedButton = document.querySelector("[data-remind-selected]");
  const counter = document.querySelector("[data-remind-count]");
  const feedback = document.querySelector("[data-publish-feedback]");
  const MAX_PER_BATCH = 50;
  let eligibleIds = [];

  const boxes = () => [...document.querySelectorAll("[data-remind-select]:not(:disabled)")];
  const selectedIds = () => boxes().filter(box => box.checked).map(box => Number(box.value));
  const refresh = () => {
    const all = boxes(), count = selectedIds().length;
    if (counter) counter.textContent = String(count);
    if (selectedButton) selectedButton.disabled = count === 0;
    if (selectAll) selectAll.checked = all.length > 0 && count === all.length;
  };
  const notify = (message, type) => {
    if (window.campaignToast) window.campaignToast(message, type);
    else if (feedback) feedback.textContent = message;
  };
  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const readJson = async response => {
    const type = response.headers.get("content-type") || "";
    if (!type.includes("application/json")) throw new Error(`Máy chủ trả dữ liệu không hợp lệ (HTTP ${response.status}).`);
    return response.json();
  };

  const renderCheck = data => {
    content.replaceChildren();
    eligibleIds = data.eligible.map(item => item.id);
    content.append(el("p", `${data.eligible.length} PGD sẽ nhận email nhắc lại · ${data.excluded.length} PGD bị loại · ${data.batch_count} batch (tối đa ${data.chunk_size} email/batch).`));
    content.append(el("p", "Link PGD đã nhận trước đó vẫn dùng được; email nhắc chứa thêm một link mới trỏ tới cùng danh sách lỗi."));
    if (data.deadline) content.append(el("p", `Hạn PGD phản hồi hiện tại: ${data.deadline}.`));
    const repeated = data.eligible.filter(item => item.reminder_count > 0);
    if (repeated.length) {
      content.append(el("p", `${repeated.length} PGD đã được nhắc trước đó (xem danh sách bên dưới).`, "crm-bulk-email-warning"));
    }
    if (data.excluded.length) {
      const box = el("details"); box.open = true;
      box.append(el("summary", `PGD bị loại (${data.excluded.length})`));
      const ul = el("ul");
      data.excluded.slice(0, 100).forEach(item => ul.append(el("li", `${item.label} — ${item.reason}`)));
      box.append(ul); content.append(box);
    }
    if (data.eligible.length) {
      const box = el("details"); box.open = data.eligible.length <= 10;
      box.append(el("summary", `PGD sẽ được nhắc (${data.eligible.length})`));
      const ul = el("ul");
      data.eligible.slice(0, 100).forEach(item => {
        const note = item.reminder_count ? ` · đã nhắc ${item.reminder_count} lần, gần nhất ${item.last_reminded_at}` : "";
        ul.append(el("li", `${item.label} → ${item.email}${note}`));
      });
      box.append(ul); content.append(box);
    }
    if (data.preview) {
      const box = el("div", undefined, "crm-email-live-preview");
      box.append(el("strong", `Xem trước (PGD ${data.preview.shop}, link giả)`));
      box.append(el("p", `To: ${data.preview.to.join(", ") || "—"} · CC: ${data.preview.cc.join(", ") || "—"} · BCC: ${data.preview.bcc.join(", ") || "—"}`));
      box.append(el("p", `Subject: ${data.preview.subject}`));
      // Nội dung đã được server render + sanitize (email_body_html).
      const body = el("div", undefined, "crm-email-preview-body"); body.innerHTML = data.preview.body;
      box.append(body); content.append(box);
    }
    confirmButton.disabled = !data.eligible.length;
  };

  const openCheck = async ids => {
    errorBox.hidden = true; confirmButton.disabled = true; eligibleIds = [];
    content.replaceChildren(el("p", "Đang kiểm tra người nhận…"));
    dialog.showModal();
    try {
      const query = ids ? `?shop_ids=${ids.join(",")}` : "";
      const response = await fetch(`${dialog.dataset.checkUrl}${query}`, {credentials: "same-origin", cache: "no-store", headers: {Accept: "application/json"}});
      const data = await readJson(response);
      if (!response.ok || !data.ok) throw new Error(data.error || "Không thể kiểm tra trước khi nhắc lại.");
      renderCheck(data);
    } catch (error) {
      content.replaceChildren(); errorBox.textContent = error.message; errorBox.hidden = false;
    }
  };

  confirmButton.addEventListener("click", async () => {
    if (!eligibleIds.length) return;
    const batches = [];
    for (let i = 0; i < eligibleIds.length; i += MAX_PER_BATCH) batches.push(eligibleIds.slice(i, i + MAX_PER_BATCH));
    const original = confirmButton.textContent;
    confirmButton.disabled = true; confirmButton.textContent = "Đang xếp hàng…"; errorBox.hidden = true;
    try {
      const response = await fetch(config.dataset.sendUrl, {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", Accept: "application/json", "X-CSRFToken": config.dataset.csrf},
        body: JSON.stringify({kind: "pgd_reminder", batches}),
      });
      const data = await readJson(response);
      if (!response.ok || !data.ok) throw new Error(data.error || `Không thể gửi nhắc lại (HTTP ${response.status}).`);
      dialog.close();
      notify(`${data.message} ${data.email_count} email nhắc lại.`, "success");
      setTimeout(() => window.location.reload(), 1200);
    } catch (error) {
      errorBox.textContent = error.message; errorBox.hidden = false; confirmButton.disabled = false;
    } finally { confirmButton.textContent = original; }
  });
  dialog.querySelectorAll("[data-close-reminder-check]").forEach(button => button.addEventListener("click", () => dialog.close()));

  document.querySelectorAll("[data-remind-select]").forEach(box => box.addEventListener("change", refresh));
  if (selectAll) selectAll.addEventListener("change", () => { boxes().forEach(box => { box.checked = selectAll.checked; }); refresh(); });
  selectedButton?.addEventListener("click", () => openCheck(selectedIds()));
  document.querySelector("[data-remind-all]")?.addEventListener("click", () => openCheck(null));
  document.querySelectorAll("[data-remind-one]").forEach(button => button.addEventListener("click", () => openCheck([Number(button.dataset.remindOne)])));
  refresh();
});
