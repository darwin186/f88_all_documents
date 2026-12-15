// Master Data · Template email: soạn template như một trình soạn thư.
// Chỉ xử lý giao diện; lưu / gửi thử vẫn là form POST thường (CSRF, kiểm tra phía server giữ nguyên).
document.addEventListener("DOMContentLoaded", () => {
  const root = document.querySelector("[data-master-email-templates]");
  if (!root) return;
  const TOKEN = /{{\s*([a-z_]+)\s*}}/g;

  // ── Tìm template ở cột trái ──
  const search = root.querySelector("[data-met-search]");
  search?.addEventListener("input", () => {
    const q = search.value.trim().toLowerCase();
    let shown = 0;
    root.querySelectorAll("[data-met-group]").forEach(group => {
      let visible = 0;
      group.querySelectorAll("[data-met-item]").forEach(item => {
        const hit = !q || item.dataset.metItem.includes(q);
        item.hidden = !hit;
        if (hit) visible++;
      });
      group.hidden = !visible;
      shown += visible;
    });
    const none = root.querySelector("[data-met-no-result]");
    if (none) none.hidden = shown > 0;
  });

  const form = root.querySelector("[data-master-template-form]");
  if (!form) return;

  const sample = JSON.parse(document.getElementById("master-email-sample-parameters")?.textContent || "{}");
  const type = form.elements.email_type;
  const subject = form.elements.subject_template;
  const body = form.elements.body_template;
  const cc = form.elements.cc_template;
  const bcc = form.elements.bcc_template;
  let bodyEditor = null; // TipTap (email_tiptap_editor.js), tạo sau khi có danh sách tham số
  const testForm = document.querySelector("[data-master-test-form]");
  const $ = selector => root.querySelector(selector);
  let active = body;
  form.elements.name?.setAttribute("placeholder", "Đặt tên template…");
  subject?.setAttribute("placeholder", "Ví dụ: Báo cáo lỗi chứng từ tháng {{report_month}}");
  cc?.setAttribute("placeholder", "email@f88.vn hoặc {{area_manager_email}}, cách nhau bằng dấu phẩy");
  bcc?.setAttribute("placeholder", "email@f88.vn hoặc tham số");
  cc?.setAttribute("rows", "1");
  bcc?.setAttribute("rows", "1");
  let saving = false;

  // ── Trạng thái "Chưa lưu" ──
  const snapshot = () => (window.campaignRichEmail?.html(body), JSON.stringify([...new FormData(form)].filter(([k]) => k !== "csrfmiddlewaretoken")));
  let saved = null; // chụp sau khi editor đã chuẩn hoá nội dung
  const isDirty = () => saved !== null && snapshot() !== saved;
  const refreshDirty = () => {
    const dirty = isDirty();
    $("[data-met-dirty]").hidden = !dirty;
    const note = $("[data-met-test-note]");
    if (note) note.hidden = !dirty;
  };
  window.addEventListener("beforeunload", event => {
    if (!saving && isDirty()) { event.preventDefault(); event.returnValue = ""; }
  });
  root.querySelectorAll("[data-met-nav]").forEach(link => link.addEventListener("click", event => {
    if (isDirty() && !window.confirm("Template có thay đổi chưa lưu. Rời trang và bỏ các thay đổi?")) event.preventDefault();
    else saving = true; // đã xác nhận, không hỏi lại ở beforeunload
  }));

  // ── Tab Xem trước / Tham số + chế độ thiết bị ──
  root.querySelectorAll("[data-met-tab]").forEach(tab => tab.addEventListener("click", () => {
    root.querySelectorAll("[data-met-tab]").forEach(t => {
      const on = t === tab;
      t.classList.toggle("is-active", on);
      t.setAttribute("aria-selected", String(on));
    });
    root.querySelectorAll("[data-met-panel]").forEach(p => { p.hidden = p.dataset.metPanel !== tab.dataset.metTab; });
    $("[data-met-device-group]").hidden = tab.dataset.metTab !== "preview";
    if (tab.dataset.metTab === "variables") $("[data-met-var-search]")?.focus();
  }));
  root.querySelectorAll("[data-met-device]").forEach(button => button.addEventListener("click", () => {
    root.querySelectorAll("[data-met-device]").forEach(b => b.classList.toggle("is-active", b === button));
    $("[data-met-mail]").classList.toggle("is-mobile", button.dataset.metDevice === "mobile");
  }));

  // ── CC / BCC thu gọn khi trống ──
  $("[data-met-cc-toggle]")?.addEventListener("click", () => {
    const box = $("[data-met-cc]");
    box.setAttribute("data-open", "");
    cc.focus();
  });

  // ── Tham số theo bước gửi ──
  const variableGroup = () => (type.value === "pgd_response" ? "pgd_response" : "area");
  const variables = () => [...root.querySelectorAll(`[data-variable-group="${variableGroup()}"] [data-met-variable]`)]
    .map(b => ({key: b.dataset.metVariable, label: b.dataset.label}));
  root.querySelectorAll("[data-met-sample]").forEach(el => {
    const value = sample[el.dataset.metSample];
    el.textContent = value === undefined ? "" : `Mẫu: ${value}`;
  });
  const updateVariables = () => {
    root.querySelectorAll("[data-variable-group]").forEach(group => {
      group.hidden = group.dataset.variableGroup !== variableGroup();
    });
  };
  const varSearch = $("[data-met-var-search]");
  varSearch?.addEventListener("input", () => {
    const q = varSearch.value.trim().toLowerCase();
    root.querySelectorAll("[data-met-variable]").forEach(b => {
      b.parentElement.hidden = !!q && !`${b.dataset.label} ${b.dataset.metVariable}`.toLowerCase().includes(q);
    });
  });

  // ── Xem trước ──
  const renderText = value => String(value || "").replace(TOKEN, (token, key) => Object.hasOwn(sample, key) ? sample[key] : token);
  const markMissing = container => {
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) if (/{{\s*[a-z_]+\s*}}/.test(walker.currentNode.nodeValue)) nodes.push(walker.currentNode);
    nodes.forEach(node => {
      const fragment = document.createDocumentFragment();
      node.nodeValue.split(/({{\s*[a-z_]+\s*}})/).forEach(part => {
        if (!part) return;
        if (/^{{\s*[a-z_]+\s*}}$/.test(part)) {
          const mark = document.createElement("span");
          mark.className = "met-token-missing";
          mark.title = "Tham số không có trong bước gửi này";
          mark.textContent = part;
          fragment.append(mark);
        } else fragment.append(part);
      });
      node.replaceWith(fragment);
    });
  };
  const updatePreview = () => {
    const recipient = variableGroup() === "pgd_response" ? sample.shop_email : sample.area_manager_email;
    $("[data-met-preview-to]").textContent = recipient || "người nhận theo bước gửi";
    const subjectEl = $("[data-master-preview-subject]");
    subjectEl.textContent = renderText(subject.value) || "(Chưa có tiêu đề)";
    markMissing(subjectEl);
    const ccText = renderText(cc.value).trim();
    const bccText = renderText(bcc.value).trim();
    $("[data-met-preview-cc-wrap]").hidden = !ccText && !bccText;
    $("[data-master-preview-cc]").textContent = ccText || "—";
    $("[data-master-preview-bcc]").textContent = bccText || "—";
    const bodyEl = $("[data-master-preview-body]");
    const html = window.campaignRichEmail?.html(body) || body.value;
    if (window.campaignRichEmail) bodyEl.innerHTML = window.campaignRichEmail.render(html, sample) || "—";
    else bodyEl.textContent = renderText(html) || "—";
    markMissing(bodyEl);
  };

  // ── Chèn tham số ──
  const insertToken = (key, field = active) => {
    const token = `{{${key}}}`;
    if (field === body && bodyEditor) bodyEditor.insertVariable(key);
    else {
      const start = field.selectionStart ?? field.value.length;
      field.setRangeText(token, start, field.selectionEnd ?? start, "end");
      field.focus();
      field.dispatchEvent(new Event("input", {bubbles: true}));
    }
    updatePreview();
    refreshDirty();
  };
  [subject, cc, bcc].forEach(field => field?.addEventListener("focus", () => { active = field; }));
  root.querySelectorAll("[data-met-variable]").forEach(button => {
    button.addEventListener("mousedown", event => event.preventDefault()); // giữ vị trí con trỏ
    button.addEventListener("click", () => {
      insertToken(button.dataset.metVariable);
      button.animate?.([{background: "#dff5e7"}, {background: "#fff"}], {duration: 500});
    });
  });

  // ── Gõ "{{" để mở gợi ý tham số ──
  const suggest = document.querySelector("[data-met-suggest]");
  let suggestState = null; // {field, query, items, index}
  const closeSuggest = () => { suggest.hidden = true; suggestState = null; };
  // Gợi ý "{{" cho tiêu đề / CC / BCC (nội dung có gợi ý riêng của TipTap).
  const caretRect = field => {
    const rect = field.getBoundingClientRect();
    return {left: rect.left, bottom: rect.bottom, top: rect.top};
  };
  const typedQuery = field => {
    const before = field.value.slice(0, field.selectionStart ?? 0);
    const match = before.match(/{{\s*([a-z_]*)$/);
    return match ? {query: match[1], length: match[0].length} : null;
  };
  const renderSuggest = () => {
    const {items, index} = suggestState;
    suggest.replaceChildren(...(items.length ? items.map((item, i) => {
      const option = document.createElement("button");
      option.type = "button";
      option.setAttribute("role", "option");
      option.className = i === index ? "is-active" : "";
      option.innerHTML = "<span></span><code></code>";
      option.querySelector("span").textContent = item.label;
      option.querySelector("code").textContent = item.key;
      option.addEventListener("mousedown", event => { event.preventDefault(); pickSuggest(i); });
      return option;
    }) : [Object.assign(document.createElement("div"), {className: "met-suggest-empty", textContent: "Không có tham số phù hợp"})]));
    suggest.querySelector(".is-active")?.scrollIntoView({block: "nearest"});
  };
  const openSuggest = field => {
    const typed = typedQuery(field);
    if (!typed) { closeSuggest(); return; }
    const q = typed.query.toLowerCase();
    const items = variables().filter(v => !q || v.key.includes(q) || v.label.toLowerCase().includes(q));
    suggestState = {field, typed, items, index: 0};
    renderSuggest();
    const rect = caretRect(field);
    suggest.hidden = false;
    const width = suggest.offsetWidth, height = suggest.offsetHeight;
    const left = Math.min(rect.left, window.innerWidth - width - 12);
    const top = rect.bottom + 6 + height > window.innerHeight ? rect.top - height - 6 : rect.bottom + 6;
    suggest.style.left = `${Math.max(12, left)}px`;
    suggest.style.top = `${Math.max(12, top)}px`;
  };
  const pickSuggest = i => {
    if (!suggestState?.items[i]) return;
    const {field, typed} = suggestState;
    const key = suggestState.items[i].key;
    closeSuggest();
    const end = field.selectionStart;
    field.setRangeText(`{{${key}}}`, end - typed.length, end, "end");
    field.dispatchEvent(new Event("input", {bubbles: true}));
    updatePreview();
    refreshDirty();
  };
  const suggestKeys = event => {
    if (!suggestState) return;
    const count = suggestState.items.length;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!count) return;
      suggestState.index = (suggestState.index + (event.key === "ArrowDown" ? 1 : count - 1)) % count;
      renderSuggest();
    } else if ((event.key === "Enter" || event.key === "Tab") && count) {
      event.preventDefault();
      pickSuggest(suggestState.index);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeSuggest();
    }
  };
  [subject, cc, bcc].forEach(field => {
    field?.addEventListener("keydown", suggestKeys);
    field?.addEventListener("input", () => openSuggest(field));
    field?.addEventListener("blur", () => setTimeout(closeSuggest, 120));
  });
  root.querySelector(".met-compose")?.addEventListener("scroll", closeSuggest, {passive: true});

  // ── Gửi thử: popover ──
  const pop = $("[data-met-pop]");
  if (pop) {
    const toggle = pop.querySelector("[data-met-pop-toggle]");
    const panel = pop.querySelector("[data-met-pop-panel]");
    const setOpen = open => {
      panel.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
      if (open) panel.querySelector("input")?.focus();
    };
    toggle.addEventListener("click", () => setOpen(panel.hidden));
    document.addEventListener("click", event => { if (!pop.contains(event.target)) setOpen(false); });
    panel.addEventListener("keydown", event => { if (event.key === "Escape") { setOpen(false); toggle.focus(); } });
    // Enter trong ô email không được gửi form Lưu.
    panel.querySelector("input")?.addEventListener("keydown", event => {
      if (event.key === "Enter") { event.preventDefault(); testForm?.requestSubmit(); }
    });
  }

  // ── Lưu: Ctrl/Cmd + S, trạng thái đang xử lý ──
  const startLoading = (button, label) => {
    if (!button) return;
    button.disabled = true;
    button.dataset.originalLabel = button.textContent;
    button.textContent = label;
  };
  document.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
      event.preventDefault();
      if (!saving) form.requestSubmit();
    }
  });
  form.addEventListener("submit", () => {
    saving = true;
    startLoading(form.querySelector("[data-master-save]"), "Đang lưu…");
  });
  testForm?.addEventListener("submit", () => {
    saving = true;
    startLoading(document.querySelector("[data-met-test-submit]"), "Đang gửi…");
  });
  window.addEventListener("pageshow", event => {
    if (!event.persisted) return;
    saving = false;
    document.querySelectorAll("[data-original-label]").forEach(button => {
      button.disabled = false;
      button.textContent = button.dataset.originalLabel;
    });
  });

  type.addEventListener("change", () => { updateVariables(); bodyEditor?.refreshVariables(); updatePreview(); });
  form.addEventListener("input", () => { updatePreview(); refreshDirty(); });
  form.addEventListener("change", refreshDirty);
  updateVariables();
  const etRoot = form.querySelector("[data-et-root]");
  if (etRoot && window.EmailTiptap) {
    bodyEditor = window.EmailTiptap.create({root: etRoot, textarea: body, variables});
    bodyEditor.editor.on("focus", () => { active = body; });
  }
  updatePreview();
  // email_rich_editor.js (cũng chạy ở DOMContentLoaded) đã chuẩn hoá nội dung: chụp mốc sau nó.
  setTimeout(() => { saved = snapshot(); refreshDirty(); }, 0);
});
