# TipTap (vendored)

`tiptap-3.35.2.min.js` là bản gộp sẵn (IIFE, biến toàn cục `window.Tiptap`) của các gói MIT:
`@tiptap/core`, `@tiptap/starter-kit`, `@tiptap/extension-placeholder`, `@tiptap/extension-bubble-menu`
(cùng `@tiptap/pm` / ProseMirror và `@floating-ui/dom`), phiên bản 3.35.2. Giấy phép nằm ở cuối file.

Export: `Editor, Node, Extension, mergeAttributes, nodeInputRule, nodePasteRule, StarterKit, Placeholder, BubbleMenu`.

Build lại (ngoài thư mục dự án):

```
npm install --ignore-scripts --save-exact @tiptap/core@3.35.2 @tiptap/starter-kit@3.35.2 @tiptap/extension-placeholder@3.35.2 @tiptap/extension-bubble-menu@3.35.2 @tiptap/pm@3.35.2 esbuild@0.28.2
# entry.js:
#   export { Editor, Node, Extension, mergeAttributes, nodeInputRule, nodePasteRule } from "@tiptap/core";
#   export { default as StarterKit } from "@tiptap/starter-kit";
#   export { Placeholder } from "@tiptap/extension-placeholder";
#   export { BubbleMenu } from "@tiptap/extension-bubble-menu";
npx esbuild entry.js --bundle --minify --format=iife --global-name=Tiptap --target=es2019 --legal-comments=eof --outfile=tiptap-3.35.2.min.js
```

Dùng bởi `static/js/email_tiptap_editor.js` (trình soạn nội dung email ở Master Data · Template email).
