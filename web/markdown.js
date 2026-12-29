"use strict";
/* Safe Markdown for answers. Every piece of text is escaped before it becomes HTML. */
window.markdown = (() => {
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatInlineMd(raw) {
    let s = escapeHtml(raw || "");
    s = s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    s = s.replace(/`([^`]+)`/g, '<code class="inline">$1</code>');
    return s;
  }

  function isMdTableSep(line) {
    const t = line.trim();
    return /^\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?$/.test(t);
  }

  function splitMdTableRow(line) {
    let t = line.trim();
    if (t.startsWith("|")) t = t.slice(1);
    if (t.endsWith("|")) t = t.slice(0, -1);
    return t.split("|").map((c) => c.trim());
  }

  function formatSimpleMarkdown(text) {
    const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i++;
        continue;
      }

      // Markdown Table
      if (trimmed.includes("|") && i + 1 < lines.length && isMdTableSep(lines[i + 1])) {
        const headers = splitMdTableRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
          bodyRows.push(splitMdTableRow(lines[i]));
          i++;
        }
        const thead = headers.map((h) => `<th>${formatInlineMd(h)}</th>`).join("");
        const tbody = bodyRows
          .map((r) => `<tr>${headers.map((_, idx) => `<td>${formatInlineMd(r[idx] ?? "")}</td>`).join("")}</tr>`)
          .join("");
        out.push(`<div class="md-table-wrap"><table class="data-table"><thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody></table></div>`);
        continue;
      }

      // Headings
      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        const lvl = Math.min(4, hMatch[1].length + 1);
        out.push(`<h${lvl} class="md-h">${formatInlineMd(hMatch[2])}</h${lvl}>`);
        i++;
        continue;
      }

      // Bullet list
      if (/^[-•*]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-•*]\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInlineMd(lines[i].trim().replace(/^[-•*]\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ul class="md-list">${items.join("")}</ul>`);
        continue;
      }

      // Numbered list
      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInlineMd(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ol class="md-list">${items.join("")}</ol>`);
        continue;
      }

      // Regular paragraph lines
      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^[-•*]\s+/.test(lines[i].trim()) &&
        !/^\d+\.\s+/.test(lines[i].trim()) &&
        !/^#{1,4}\s+/.test(lines[i].trim()) &&
        !(lines[i].includes("|") && i + 1 < lines.length && isMdTableSep(lines[i + 1]))
      ) {
        para.push(formatInlineMd(lines[i]));
        i++;
      }
      out.push(`<p class="md-p">${para.join("<br/>")}</p>`);
    }

    return out.join("");
  }

  return { escapeHtml, formatSimpleMarkdown };
})();
