// Trình soạn nội dung email dựa trên TipTap (static/vendor/tiptap).
// - Tham số {{key}} hiển thị thành chip, lưu ra lại đúng chữ {{key}}.
// - Chỉ bật các định dạng mà bộ lọc server (services/email_html.py) cho phép:
//   p, br, strong, em, u, s, ul, ol, li, blockquote, h2, h3, a. Server vẫn lọc lại khi lưu.
// Dùng: const api = window.EmailTiptap.create({root, textarea, variables, onChange});
(function () {
  "use strict";
  const T = window.Tiptap;
  if (!T) return;

  const TOKEN_TEXT = /{{\s*([a-z_]+)\s*}}/g;
  const URL_TOKEN = /^{{\s*(response_url|manager_url|report_url|report_guide_url|confirmation_guide_url)\s*}}$/;
  const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

  const safeHref = value => {
    const href = String(value || "").trim();
    if (URL_TOKEN.test(href)) return href.replace(/\s+/g, "");
    try { return ["http:", "https:", "mailto:"].includes(new URL(href).protocol) ? href : ""; }
    catch (_) { return ""; }
  };

  // HTML đã lưu -> HTML cho editor: đổi chữ {{key}} (ngoài thuộc tính) thành <span data-variable>.
  const toEditorHtml = stored => {
    let html = stored || "";
    if (!/<\/?[a-z][^>]*>/i.test(html)) html = escapeHtml(html).split(/\r?\n\r?\n/).map(p => `<p>${p.replace(/\r?\n/g, "<br>")}</p>`).join("");
    const tpl = document.createElement("template");
    tpl.innerHTML = html;
    // Nội dung cũ (contenteditable) dùng <div> làm đoạn: đổi sang <p> để không bị dồn dòng.
    [...tpl.content.querySelectorAll("div")].reverse().forEach(div => {
      const hasBlock = [...div.children].some(el => /^(P|DIV|UL|OL|BLOCKQUOTE|H2|H3)$/.test(el.tagName));
      if (hasBlock) { div.replaceWith(...div.childNodes); return; }
      const p = document.createElement("p");
      p.append(...div.childNodes);
      div.replaceWith(p);
    });
    const walker = document.createTreeWalker(tpl.content, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) if (/{{\s*[a-z_]+\s*}}/.test(walker.currentNode.nodeValue)) nodes.push(walker.currentNode);
    nodes.forEach(node => {
      const frag = document.createDocumentFragment();
      node.nodeValue.split(/({{\s*[a-z_]+\s*}})/).forEach(part => {
        const m = part.match(/^{{\s*([a-z_]+)\s*}}$/);
        if (m) {
          const span = document.createElement("span");
          span.setAttribute("data-variable", m[1]);
          frag.append(span);
        } else if (part) frag.append(part);
      });
      node.replaceWith(frag);
    });
    return tpl.innerHTML;
  };

  // HTML của editor -> HTML lưu: chip trở lại chữ {{key}}, bỏ thuộc tính thừa, đoạn trống cuối.
  const toStoredHtml = editorHtml => {
    const tpl = document.createElement("template");
    tpl.innerHTML = editorHtml;
    tpl.content.querySelectorAll("span[data-variable]").forEach(span => span.replaceWith(`{{${span.getAttribute("data-variable")}}}`));
    tpl.content.querySelectorAll("a").forEach(a => {
      const href = safeHref(a.getAttribute("href"));
      [...a.attributes].forEach(attr => a.removeAttribute(attr.name));
      if (href) { a.setAttribute("href", href); a.setAttribute("target", "_blank"); a.setAttribute("rel", "noopener noreferrer"); }
    });
    const clean = window.campaignRichEmail?.sanitize;
    let html = tpl.innerHTML.replace(/(<p><\/p>)+$/, "").trim();
    if (html === "<p></p>") html = "";
    return clean ? clean(html) : html;
  };

  const SLASH_ITEMS = [
    {id: "paragraph", label: "Đoạn văn", hint: "Chữ thường", keys: "doan van p text", run: c => c.setParagraph()},
    {id: "h2", label: "Tiêu đề lớn", hint: "H2", keys: "tieu de lon heading h2", run: c => c.setHeading({level: 2})},
    {id: "h3", label: "Tiêu đề nhỏ", hint: "H3", keys: "tieu de nho heading h3", run: c => c.setHeading({level: 3})},
    {id: "bullet", label: "Danh sách chấm", hint: "•", keys: "danh sach cham bullet list", run: c => c.toggleBulletList()},
    {id: "ordered", label: "Danh sách số", hint: "1.", keys: "danh sach so ordered number list", run: c => c.toggleOrderedList()},
    {id: "quote", label: "Trích dẫn", hint: "❝", keys: "trich dan quote blockquote", run: c => c.toggleBlockquote()},
  ];
  const fold = s => String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/g, "d").toLowerCase();

  function create({root, textarea, variables, onChange, placeholder}) {
    const surface = root.querySelector("[data-et-surface]");
    const bubble = root.querySelector("[data-et-bubble]");
    const linkBox = root.querySelector("[data-et-link]");
    const buttons = [...root.querySelectorAll("[data-et-cmd]")];
    bubble.remove(); // BubbleMenu tự gắn lại khi có vùng chọn
    const menu = document.createElement("div");
    menu.className = "et-menu";
    menu.setAttribute("role", "listbox");
    menu.hidden = true;
    // Trong <dialog> (top layer) menu phải nằm trong dialog, nếu không sẽ bị che.
    (root.closest("dialog") || document.body).append(menu);

    let linkOpen = false;
    const labelOf = key => variables().find(v => v.key === key)?.label;

    const Variable = T.Node.create({
      name: "variable",
      group: "inline",
      inline: true,
      atom: true,
      selectable: true,
      addAttributes() {
        return {key: {default: null, parseHTML: el => el.getAttribute("data-variable"), renderHTML: attrs => ({"data-variable": attrs.key})}};
      },
      parseHTML() { return [{tag: "span[data-variable]"}]; },
      renderHTML({HTMLAttributes}) { return ["span", HTMLAttributes]; },
      renderText({node}) { return `{{${node.attrs.key}}}`; },
      addNodeView() {
        return ({node}) => {
          const dom = document.createElement("span");
          const key = node.attrs.key;
          const label = labelOf(key);
          dom.className = `et-chip${label ? "" : " is-unknown"}`;
          dom.contentEditable = "false";
          dom.dataset.variable = key;
          dom.title = label ? `{{${key}}}` : `{{${key}}} — tham số không dùng được ở bước gửi này`;
          dom.textContent = label || key;
          return {dom};
        };
      },
      addInputRules() {
        return [T.nodeInputRule({find: /{{\s*([a-z_]+)\s*}}$/, type: this.type, getAttributes: m => ({key: m[1]})})];
      },
      addPasteRules() {
        return [T.nodePasteRule({find: /{{\s*([a-z_]+)\s*}}/g, type: this.type, getAttributes: m => ({key: m[1]})})];
      },
    });

    // ── Menu gợi ý: "{{" chèn tham số, "/" đổi kiểu khối ──
    let refreshButtons = null;
    let menuState = null; // {kind, from, to, items, index}
    const closeMenu = () => { menu.hidden = true; menuState = null; };
    const renderMenu = () => {
      const {items, index, kind} = menuState;
      menu.replaceChildren();
      if (!items.length) {
        menu.append(Object.assign(document.createElement("div"), {className: "et-menu-empty", textContent: kind === "var" ? "Không có tham số phù hợp" : "Không có lệnh phù hợp"}));
        return;
      }
      const head = Object.assign(document.createElement("div"), {className: "et-menu-head", textContent: kind === "var" ? "Chèn tham số" : "Đổi kiểu khối"});
      menu.append(head);
      items.forEach((item, i) => {
        const b = document.createElement("button");
        b.type = "button";
        b.setAttribute("role", "option");
        b.className = i === index ? "is-active" : "";
        b.append(Object.assign(document.createElement("span"), {textContent: item.label}),
          Object.assign(document.createElement(kind === "var" ? "code" : "em"), {textContent: kind === "var" ? item.key : item.hint}));
        b.addEventListener("mousedown", e => { e.preventDefault(); pick(i); });
        menu.append(b);
      });
      menu.querySelector(".is-active")?.scrollIntoView({block: "nearest"});
    };
    const pick = i => {
      if (!menuState?.items[i]) return;
      const {kind, from, to, items} = menuState;
      const item = items[i];
      closeMenu();
      const chain = editor.chain().focus().deleteRange({from, to});
      if (kind === "var") chain.insertContent([{type: "variable", attrs: {key: item.key}}, {type: "text", text: " "}]).run();
      else item.run(chain).run();
    };
    const updateMenu = () => {
      const {state, view} = editor;
      const {selection} = state;
      if (!selection.empty || !editor.isFocused) { closeMenu(); return; }
      const $from = selection.$from;
      const before = $from.parent.textBetween(0, $from.parentOffset, undefined, "￼");
      let match = before.match(/{{\s*([a-z_]*)$/);
      let kind = "var";
      if (!match) { match = before.match(/(?:^|\s)\/([^\s/]*)$/); kind = "slash"; }
      if (!match) { closeMenu(); return; }
      const q = fold(match[1]);
      const length = kind === "var" ? match[0].length : match[1].length + 1;
      const items = kind === "var"
        ? variables().filter(v => !q || v.key.includes(q) || fold(v.label).includes(q))
        : SLASH_ITEMS.filter(item => !q || fold(item.label).includes(q) || item.keys.includes(q));
      if (kind === "slash" && !items.length) { closeMenu(); return; }
      const prevKind = menuState?.kind;
      menuState = {kind, from: selection.from - length, to: selection.from, items, index: prevKind === kind ? Math.min(menuState.index, Math.max(0, items.length - 1)) : 0};
      renderMenu();
      menu.hidden = false;
      positionMenu();
    };
    // Đặt menu cạnh con trỏ; gọi lại khi trang/dialog cuộn (gõ chữ cũng làm dialog tự cuộn).
    const positionMenu = () => {
      if (!menuState) return;
      const rect = editor.view.coordsAtPos(editor.state.selection.from);
      if (rect.bottom < 0 || rect.top > innerHeight) { closeMenu(); return; }
      const w = menu.offsetWidth, h = menu.offsetHeight;
      menu.style.left = `${Math.max(12, Math.min(rect.left, innerWidth - w - 12))}px`;
      menu.style.top = `${rect.bottom + 6 + h > innerHeight ? rect.top - h - 6 : rect.bottom + 6}px`;
    };
    const menuKeys = event => {
      if (!menuState) return false;
      const n = menuState.items.length;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (n) { menuState.index = (menuState.index + (event.key === "ArrowDown" ? 1 : n - 1)) % n; renderMenu(); }
        return true;
      }
      if ((event.key === "Enter" || event.key === "Tab") && n) { pick(menuState.index); return true; }
      if (event.key === "Escape") { closeMenu(); return true; }
      return false;
    };

    const editor = new T.Editor({
      element: surface,
      extensions: [
        T.StarterKit.configure({
          heading: {levels: [2, 3]},
          code: false, codeBlock: false, horizontalRule: false,
          link: {openOnClick: false, autolink: true, linkOnPaste: true, defaultProtocol: "https",
            protocols: ["mailto"], isAllowedUri: url => !!safeHref(url),
            HTMLAttributes: {target: "_blank", rel: "noopener noreferrer"}},
        }),
        T.Placeholder.configure({placeholder: placeholder || "Soạn nội dung email… Gõ {{ để chèn tham số, / để đổi kiểu khối"}),
        T.BubbleMenu.configure({
          element: bubble,
          shouldShow: ({editor: ed, view, state, from, to}) => from !== to && view.hasFocus() && !linkOpen
            && !ed.isActive("variable") && state.doc.textBetween(from, to).trim().length > 0,
        }),
        Variable,
      ],
      content: toEditorHtml(textarea.value),
      editorProps: {
        attributes: {class: "et-content", "aria-multiline": "true", role: "textbox", "aria-label": "Nội dung email"},
        handleKeyDown: (_view, event) => menuKeys(event),
      },
    });

    const sync = () => {
      textarea.value = toStoredHtml(editor.getHTML());
      textarea.dispatchEvent(new Event("input", {bubbles: true}));
    };
    // Mọi "{{key}}" hoàn chỉnh trong chữ (gõ bằng bộ gõ, dán, kéo thả) -> chip.
    const convertTokens = () => {
      const {state} = editor;
      const found = [];
      state.doc.descendants((node, pos) => {
        if (!node.isText) return;
        const re = /{{\s*([a-z_]+)\s*}}/g;
        let m;
        while ((m = re.exec(node.text))) found.push({from: pos + m.index, to: pos + m.index + m[0].length, key: m[1], marks: node.marks});
      });
      if (!found.length) return false;
      const tr = state.tr;
      found.reverse().forEach(f => tr.replaceWith(f.from, f.to, state.schema.nodes.variable.create({key: f.key}, null, f.marks)));
      editor.view.dispatch(tr.setMeta("etTokens", true));
      return true;
    };
    editor.on("update", ({transaction}) => {
      if (!transaction.getMeta("etTokens") && convertTokens()) return; // lần update sau sẽ sync
      sync(); updateMenu(); onChange?.();
    });
    editor.on("selectionUpdate", updateMenu);
    editor.on("blur", () => setTimeout(() => { if (!editor.isFocused) closeMenu(); }, 120));
    editor.on("transaction", () => refreshButtons?.());
    document.addEventListener("scroll", event => { if (!menu.contains(event.target)) positionMenu(); }, {capture: true, passive: true});
    textarea.value = toStoredHtml(editor.getHTML()); // chuẩn hoá, không tính là thay đổi
    editor.on("blur", () => { if (convertTokens()) sync(); });

    // ── Thanh công cụ + menu nổi ──
    const commands = {
      undo: c => c.undo(), redo: c => c.redo(),
      paragraph: c => c.setParagraph(), h2: c => c.toggleHeading({level: 2}), h3: c => c.toggleHeading({level: 3}),
      bold: c => c.toggleBold(), italic: c => c.toggleItalic(), underline: c => c.toggleUnderline(), strike: c => c.toggleStrike(),
      bullet: c => c.toggleBulletList(), ordered: c => c.toggleOrderedList(), quote: c => c.toggleBlockquote(),
      clear: c => c.unsetAllMarks().clearNodes(),
    };
    const isActive = {
      paragraph: () => editor.isActive("paragraph") && !editor.isActive("bulletList") && !editor.isActive("orderedList") && !editor.isActive("blockquote"),
      h2: () => editor.isActive("heading", {level: 2}), h3: () => editor.isActive("heading", {level: 3}),
      bold: () => editor.isActive("bold"), italic: () => editor.isActive("italic"), underline: () => editor.isActive("underline"), strike: () => editor.isActive("strike"),
      bullet: () => editor.isActive("bulletList"), ordered: () => editor.isActive("orderedList"), quote: () => editor.isActive("blockquote"),
      link: () => editor.isActive("link"),
    };
    refreshButtons = () => buttons.forEach(b => {
      const cmd = b.dataset.etCmd;
      b.classList.toggle("is-active", !!isActive[cmd]?.());
      if (cmd === "undo") b.disabled = !editor.can().undo();
      if (cmd === "redo") b.disabled = !editor.can().redo();
    });
    buttons.forEach(b => {
      b.addEventListener("mousedown", e => e.preventDefault());
      b.addEventListener("click", () => {
        const cmd = b.dataset.etCmd;
        if (cmd === "link") { openLink(b); return; }
        commands[cmd]?.(editor.chain().focus()).run();
      });
    });

    // ── Hộp chèn link (URL hoặc tham số link) ──
    const linkInput = linkBox.querySelector("input");
    const linkError = linkBox.querySelector("[data-et-link-error]");
    const linkTokens = linkBox.querySelector("[data-et-link-tokens]");
    const closeLink = (focus = true) => {
      linkOpen = false;
      linkBox.hidden = true;
      if (focus) editor.commands.focus();
    };
    const openLink = anchorEl => {
      linkOpen = true;
      const current = editor.getAttributes("link").href || "";
      linkInput.value = current;
      linkError.hidden = true;
      linkTokens.replaceChildren(...variables().filter(v => URL_TOKEN.test(`{{${v.key}}}`)).map(v => {
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = v.label;
        b.title = `{{${v.key}}}`;
        b.addEventListener("click", () => { linkInput.value = `{{${v.key}}}`; applyLink(); });
        return b;
      }));
      linkBox.querySelector("[data-et-link-remove]").hidden = !current;
      const r = anchorEl.getBoundingClientRect();
      linkBox.hidden = false;
      linkBox.style.left = `${Math.max(12, Math.min(r.left, innerWidth - linkBox.offsetWidth - 12))}px`;
      linkBox.style.top = `${r.bottom + 8}px`;
      linkInput.focus();
      linkInput.select();
    };
    const applyLink = () => {
      const raw = linkInput.value.trim();
      const href = safeHref(/^[\w.-]+\.[a-z]{2,}/i.test(raw) ? `https://${raw}` : raw);
      if (!href) { linkError.hidden = false; linkInput.focus(); return; }
      const chain = editor.chain().focus().extendMarkRange("link");
      if (editor.state.selection.empty && !editor.isActive("link")) chain.insertContent({type: "text", text: href, marks: [{type: "link", attrs: {href}}]}).run();
      else chain.setLink({href}).run();
      closeLink(false);
    };
    linkBox.querySelector("[data-et-link-apply]").addEventListener("click", applyLink);
    linkBox.querySelector("[data-et-link-remove]").addEventListener("click", () => { editor.chain().focus().extendMarkRange("link").unsetLink().run(); closeLink(false); });
    linkInput.addEventListener("keydown", e => {
      if (e.key === "Enter") { e.preventDefault(); applyLink(); }
      if (e.key === "Escape") { e.preventDefault(); closeLink(); }
    });
    document.addEventListener("mousedown", e => {
      if (linkOpen && !linkBox.contains(e.target) && !e.target.closest("[data-et-cmd='link']")) closeLink(false);
    });

    refreshButtons();
    return {
      editor,
      element: surface,
      insertVariable(key) {
        editor.chain().focus().insertContent([{type: "variable", attrs: {key}}, {type: "text", text: " "}]).run();
      },
      // Bước gửi đổi -> vẽ lại chip để nhãn / cảnh báo theo đúng bộ tham số.
      refreshVariables() {
        const {from, to} = editor.state.selection;
        editor.commands.setContent(toEditorHtml(textarea.value), {emitUpdate: false});
        try { editor.commands.setTextSelection({from, to}); } catch (_) { /* vị trí cũ không còn */ }
      },
      html: () => textarea.value,
      focus: () => editor.commands.focus(),
    };
  }

  window.EmailTiptap = {create, toEditorHtml, toStoredHtml};
})();
