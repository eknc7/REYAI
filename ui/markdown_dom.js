/**
 * REYAI CSP-Safe Zero-innerHTML Markdown DOM Renderer.
 *
 * Strictly constructs every element with document.createElement / textContent.
 * Zero innerHTML, outerHTML, insertAdjacentHTML, eval, or unsafe href schemes.
 */

function isSafeHttpUrl(rawUrl) {
  const clean = String(rawUrl || "").trim();
  if (!clean) return false;
  try {
    const parsed = new URL(clean);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

function appendInlineNodes(parent, text) {
  const src = String(text || "");
  if (!src) return;
  // Match inline code, bold, italic, or markdown links
  const tokenRe = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\[[^\]\n]+\]\([^)\n]+\)|(?<!\*)\*[^*\n]+\*(?!\*))/g;
  let lastIdx = 0;
  let m;
  while ((m = tokenRe.exec(src)) !== null) {
    if (m.index > lastIdx) {
      parent.appendChild(document.createTextNode(src.slice(lastIdx, m.index)));
    }
    const tok = m[0];
    if (tok.startsWith("`") && tok.endsWith("`") && tok.length >= 2) {
      const codeEl = document.createElement("code");
      codeEl.className = "md-inline-code";
      codeEl.textContent = tok.slice(1, -1);
      parent.appendChild(codeEl);
    } else if ((tok.startsWith("**") && tok.endsWith("**")) || (tok.startsWith("__") && tok.endsWith("__"))) {
      const strongEl = document.createElement("strong");
      appendInlineNodes(strongEl, tok.slice(2, -2));
      parent.appendChild(strongEl);
    } else if (tok.startsWith("*") && tok.endsWith("*") && tok.length >= 2) {
      const emEl = document.createElement("em");
      emEl.textContent = tok.slice(1, -1);
      parent.appendChild(emEl);
    } else if (tok.startsWith("[")) {
      const linkMatch = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(tok);
      if (linkMatch && isSafeHttpUrl(linkMatch[2])) {
        const a = document.createElement("a");
        a.className = "md-link";
        a.href = linkMatch[2].trim();
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = linkMatch[1];
        parent.appendChild(a);
      } else {
        parent.appendChild(document.createTextNode(tok));
      }
    } else {
      parent.appendChild(document.createTextNode(tok));
    }
    lastIdx = tokenRe.lastIndex;
  }
  if (lastIdx < src.length) {
    parent.appendChild(document.createTextNode(src.slice(lastIdx)));
  }
}

function buildCodeBlockElement(lang, codeText, onCopyCode) {
  const wrap = document.createElement("div");
  wrap.className = "md-code-block";

  const head = document.createElement("div");
  head.className = "md-code-head";

  const langSpan = document.createElement("span");
  langSpan.className = "md-code-lang";
  langSpan.textContent = (lang || "kod").trim().toLowerCase();

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn-ghost-xs md-code-copy-btn";
  copyBtn.setAttribute("aria-label", "Kodu Kopyala");
  copyBtn.textContent = "Kopyala";
  copyBtn.addEventListener("click", async () => {
    try {
      if (typeof onCopyCode === "function") {
        await onCopyCode(codeText);
      } else if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(codeText);
      }
      copyBtn.textContent = "Kopyalandı";
      setTimeout(() => {
        copyBtn.textContent = "Kopyala";
      }, 1500);
    } catch {
      copyBtn.textContent = "Kopyalanamadı";
      setTimeout(() => {
        copyBtn.textContent = "Kopyala";
      }, 1500);
    }
  });

  head.append(langSpan, copyBtn);

  const pre = document.createElement("pre");
  pre.className = "md-code-pre";
  const code = document.createElement("code");
  code.className = "md-code-body";
  code.textContent = codeText;
  pre.appendChild(code);

  wrap.append(head, pre);
  return wrap;
}

function isTableSeparatorLine(line) {
  const trimmed = String(line || "").trim();
  if (!trimmed.includes("|")) return false;
  const cells = trimmed.replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
  return cells.length >= 2 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function splitTableCells(line) {
  return String(line || "")
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());
}

export function renderMarkdownToFragment(rawText, { onCopyCode = null } = {}) {
  const frag = document.createDocumentFragment();
  const normalized = String(rawText || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  if (!normalized.trim()) return frag;

  const lines = normalized.split("\n");
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // 1. Fenced code block (```lang ... ```)
    const fenceMatch = /^```([A-Za-z0-9_+#.-]*)\s*$/.exec(trimmed);
    if (fenceMatch) {
      const lang = fenceMatch[1] || "";
      const codeLines = [];
      i += 1;
      while (i < lines.length && !/^```\s*$/.test(lines[i].trim())) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length && /^```\s*$/.test(lines[i].trim())) {
        i += 1;
      }
      frag.appendChild(buildCodeBlockElement(lang, codeLines.join("\n"), onCopyCode));
      continue;
    }

    // 2. Headings (# .. ######)
    const hMatch = /^(#{1,6})\s+(.+)$/.exec(trimmed);
    if (hMatch) {
      const lvl = Math.min(5, Math.max(2, hMatch[1].length + 1));
      const hEl = document.createElement(`h${lvl}`);
      hEl.className = `md-h md-h${hMatch[1].length}`;
      appendInlineNodes(hEl, hMatch[2].trim());
      frag.appendChild(hEl);
      i += 1;
      continue;
    }

    // 3. Horizontal rule
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      const hr = document.createElement("hr");
      hr.className = "md-hr";
      frag.appendChild(hr);
      i += 1;
      continue;
    }

    // 4. Table (header row + separator row)
    if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1])) {
      const headers = splitTableCells(lines[i]);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().includes("|") && !/^```/.test(lines[i].trim())) {
        bodyRows.push(splitTableCells(lines[i]));
        i += 1;
      }
      const wrap = document.createElement("div");
      wrap.className = "md-table-wrap";
      const table = document.createElement("table");
      table.className = "md-table";
      const thead = document.createElement("thead");
      const hTr = document.createElement("tr");
      for (const hCell of headers) {
        const th = document.createElement("th");
        appendInlineNodes(th, hCell);
        hTr.appendChild(th);
      }
      thead.appendChild(hTr);
      table.appendChild(thead);

      const tbody = document.createElement("tbody");
      for (const rCells of bodyRows) {
        const tr = document.createElement("tr");
        for (let c = 0; c < headers.length; c += 1) {
          const td = document.createElement("td");
          appendInlineNodes(td, rCells[c] || "");
          tr.appendChild(td);
        }
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
      frag.appendChild(wrap);
      continue;
    }

    // 5. Blockquote (> ...)
    if (/^>\s?/.test(trimmed)) {
      const bqLines = [];
      while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
        bqLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      const bq = document.createElement("blockquote");
      bq.className = "md-quote";
      appendInlineNodes(bq, bqLines.join("\n"));
      frag.appendChild(bq);
      continue;
    }

    // 6. Unordered list (-, *, •)
    if (/^[-*•]\s+/.test(trimmed)) {
      const ul = document.createElement("ul");
      ul.className = "md-list";
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        const li = document.createElement("li");
        appendInlineNodes(li, lines[i].trim().replace(/^[-*•]\s+/, ""));
        ul.appendChild(li);
        i += 1;
      }
      frag.appendChild(ul);
      continue;
    }

    // 7. Ordered list (1. ...)
    if (/^\d+[.)]\s+/.test(trimmed)) {
      const ol = document.createElement("ol");
      ol.className = "md-list md-ol";
      while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
        const li = document.createElement("li");
        appendInlineNodes(li, lines[i].trim().replace(/^\d+[.)]\s+/, ""));
        ol.appendChild(li);
        i += 1;
      }
      frag.appendChild(ol);
      continue;
    }

    // 8. Paragraph (collect contiguous plain lines)
    const pLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^```/.test(lines[i].trim()) &&
      !/^#{1,6}\s+/.test(lines[i].trim()) &&
      !/^[-*•]\s+/.test(lines[i].trim()) &&
      !/^\d+[.)]\s+/.test(lines[i].trim()) &&
      !/^>\s?/.test(lines[i].trim()) &&
      !(lines[i].trim().includes("|") && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1]))
    ) {
      pLines.push(lines[i]);
      i += 1;
    }
    const p = document.createElement("p");
    p.className = "md-p";
    for (let idx = 0; idx < pLines.length; idx += 1) {
      if (idx > 0) p.appendChild(document.createElement("br"));
      appendInlineNodes(p, pLines[idx]);
    }
    frag.appendChild(p);
  }

  return frag;
}

export function renderMarkdownInto(containerEl, rawText, opts = {}) {
  if (!containerEl) return;
  containerEl.replaceChildren(renderMarkdownToFragment(rawText, opts));
}
