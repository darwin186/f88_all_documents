document.addEventListener("DOMContentLoaded", () => {
  const allowedTags = new Set(["P", "BR", "DIV", "STRONG", "B", "EM", "I", "U", "S", "UL", "OL", "LI", "BLOCKQUOTE", "H2", "H3", "A"]);
  const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));
  const normalizeHref = value => {
    const href = (value || "").trim();
    let decoded;
    try { decoded = decodeURIComponent(href); } catch (_) { return href; }
    const tokenPattern = /^{{\s*(response_url|manager_url|report_url|report_guide_url|confirmation_guide_url)\s*}}$/;
    let match = decoded.match(tokenPattern);
    if (match) return `{{${match[1]}}}`;
    try {
      const url = new URL(decoded, window.location.href);
      // URL.pathname may encode braces again, so inspect the decoded path.
      const path = decodeURIComponent(url.pathname);
      const lastSlash = path.lastIndexOf("/");
      match = path.slice(lastSlash + 1).match(tokenPattern);
      if (match && ["http:", "https:"].includes(url.protocol)
          && path.slice(0, lastSlash).replace(/\/$/, "").endsWith("/master-data/email-templates")
          && !url.search && !url.hash) return `{{${match[1]}}}`;
    } catch (_) { /* Keep other links unchanged; safeHref validates their protocol. */ }
    return href;
  };
  const safeHref = value => {
    const href = normalizeHref(value);
    if (/\{\{[^{}]+}}/.test(href)) return href;
    try { return ["http:", "https:", "mailto:"].includes(new URL(href).protocol) ? href : ""; }
    catch (_) { return ""; }
  };
  const sanitize = html => {
    const template = document.createElement("template");
    template.innerHTML = html || "";
    const clean = node => {
      [...node.childNodes].forEach(child => {
        if (child.nodeType === Node.COMMENT_NODE) { child.remove(); return; }
        if (child.nodeType !== Node.ELEMENT_NODE) return;
        if (!allowedTags.has(child.tagName)) {
          child.replaceWith(...child.childNodes);
          return;
        }
        const href = child.tagName === "A" ? safeHref(child.getAttribute("href")) : "";
        [...child.attributes].forEach(attribute => child.removeAttribute(attribute.name));
        if (child.tagName === "A" && href) {
          child.setAttribute("href", href);
          child.setAttribute("target", "_blank");
          child.setAttribute("rel", "noopener noreferrer");
        }
        clean(child);
      });
    };
    clean(template.content);
    return template.innerHTML.trim();
  };
  const initialHtml = value => /<\/?[a-z][^>]*>/i.test(value || "")
    ? sanitize(value)
    : escapeHtml(value || "").replace(/\r\n?|\n/g, "<br>");
  const render = (template, context) => sanitize(sanitize(template || "").replace(/{{\s*([a-z_]+)\s*}}/g, (token, key) => Object.hasOwn(context, key) ? escapeHtml(context[key]) : token));

  // Khai báo trước khi khởi tạo: trình soạn TipTap dùng sanitize khi đồng bộ.
  window.campaignRichEmail = {
    sanitize,
    render,
    insert(source, token) { source?._richEmail?.insert(token); },
    html(source) { return source?._richEmail?.html() ?? sanitize(source?.value || ""); },
  };

  document.querySelectorAll("[data-rich-email-field]").forEach(wrapper => {
    // Có TipTap (components/rich_email_editor.html + static/js/email_tiptap_editor.js): dùng TipTap,
    // giữ nguyên API source._richEmail để response_monitor.js / area_email_config.js không phải đổi.
    const etRoot = wrapper.querySelector("[data-et-root]");
    if (etRoot && window.EmailTiptap) {
      const textarea = wrapper.querySelector("textarea");
      if (!textarea) return;
      const scope = wrapper.closest("form") || document;
      const variables = () => [...scope.querySelectorAll("[data-email-variable], [data-area-email-variable]")]
        .map(b => ({key: b.dataset.emailVariable || b.dataset.areaEmailVariable, label: b.title || b.textContent.trim()}));
      const api = window.EmailTiptap.create({root: etRoot, textarea, variables});
      const surface = etRoot.querySelector("[data-rich-email-editor]");
      api.editor.on("focus", () => surface?.dispatchEvent(new FocusEvent("focus")));
      textarea._richEmail = {
        insert(token) {
          const match = String(token).match(/^{{\s*([a-z_]+)\s*}}$/);
          if (match) api.insertVariable(match[1]);
          else api.editor.chain().focus().insertContent(String(token)).run();
        },
        html: () => api.html(),
      };
      return;
    }
    const source = wrapper.querySelector("textarea");
    const editor = wrapper.querySelector("[data-rich-email-editor]");
    if (!source || !editor) return;
    editor.innerHTML = initialHtml(source.value);
    let savedRange = null;
    const rememberSelection = () => {
      const selection = window.getSelection();
      if (selection?.rangeCount && editor.contains(selection.anchorNode)) savedRange = selection.getRangeAt(0).cloneRange();
    };
    const sync = (notify = true) => {
      const cleaned = sanitize(editor.innerHTML);
      source.value = cleaned;
      if (notify) source.dispatchEvent(new Event("input", {bubbles: true}));
      return cleaned;
    };
    const restoreSelection = () => {
      editor.focus();
      if (!savedRange) return;
      const selection = window.getSelection();
      selection.removeAllRanges(); selection.addRange(savedRange);
    };
    editor.addEventListener("click", event => {
      if (event.target.closest("a")) event.preventDefault();
    });
    editor.addEventListener("input", () => { rememberSelection(); sync(); });
    editor.addEventListener("keyup", rememberSelection);
    editor.addEventListener("mouseup", rememberSelection);
    editor.addEventListener("paste", () => setTimeout(() => { editor.innerHTML = sync(false); sync(); }, 0));
    wrapper.querySelectorAll("[data-rich-command]").forEach(button => {
      button.addEventListener("mousedown", event => event.preventDefault());
      button.addEventListener("click", () => {
        restoreSelection();
        const command = button.dataset.richCommand;
        if (command === "createLink") {
          const href = window.prompt("Nhập URL hoặc tham số link, ví dụ {{response_url}}:", "https://");
          if (!href) return;
          if (!safeHref(href)) { window.campaignToast?.("Liên kết không hợp lệ.", "error"); return; }
          const normalized = safeHref(href);
          const selection = window.getSelection();
          if (!selection?.rangeCount || !editor.contains(selection.anchorNode)) return;
          const range = selection.getRangeAt(0);
          const link = document.createElement("a");
          link.setAttribute("href", normalized);
          link.setAttribute("target", "_blank");
          link.setAttribute("rel", "noopener noreferrer");
          if (range.collapsed) link.textContent = normalized;
          else link.append(range.extractContents());
          range.insertNode(link);
          range.setStartAfter(link); range.collapse(true);
          selection.removeAllRanges(); selection.addRange(range);
        } else {
          document.execCommand(command, false, null);
        }
        rememberSelection(); sync();
      });
    });
    source._richEmail = {
      insert(token) { restoreSelection(); document.execCommand("insertText", false, token); rememberSelection(); sync(); },
      html() { return sync(false); },
    };
    source.closest("form")?.addEventListener("submit", () => sync(false));
  });

});
