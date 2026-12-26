  /* ==================== LIGHTWEIGHT ZERO-DEP MARKDOWN RENDERER ==================== */
  function renderInlineMd(rawLine) {
    let s = esc(rawLine);
    // Extract inline code first so markdown inside backticks stays literal
    const codeSpans = [];
    s = s.replace(/`([^`]+)`/g, (_, code) => {
      const token = `\x00C${codeSpans.length}\x00`;
      codeSpans.push(`<code>${code}</code>`);
      return token;
    });
    // Safe external links only (http/https)
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:]|$)/g, "$1<em>$2</em>");
    s = s.replace(/\x00C(\d+)\x00/g, (_, idx) => codeSpans[Number(idx)] || "");
    return s;
  }

  function renderRichMarkdown(rawText) {
    const src = String(rawText || "").replace(/\r\n/g, "\n");
    if (!src.trim()) return "";

    const lines = src.split("\n");
    let i = 0;
    const headerMeta = [];

    // Parse optional Organon preamble lines (`# Rule: ...`, `Path: ...`)
    while (i < lines.length && lines[i].trim() === "") i++;
    if (i < lines.length && /^#\s+(Rule|Doc|Skill|Memory|Retro|MCP)\s*:/i.test(lines[i])) {
      headerMeta.push({ k: "Node", v: lines[i].replace(/^#\s+/, "").trim() });
      i++;
      while (i < lines.length && (/^(Path|URI|Root|Lines|Bytes)\s*:/i.test(lines[i]) || lines[i].trim() === "")) {
        const ln = lines[i].trim();
        if (ln) {
          const col = ln.indexOf(":");
          if (col > 0) headerMeta.push({ k: ln.slice(0, col).trim(), v: ln.slice(col + 1).trim() });
        }
        i++;
      }
    }

    // Parse optional YAML frontmatter (`--- ... ---`) into collapsible chips
    const fmEntries = [];
    if (i < lines.length && lines[i].trim() === "---") {
      let endIdx = -1;
      for (let j = i + 1; j < Math.min(lines.length, i + 45); j++) {
        if (lines[j].trim() === "---") {
          endIdx = j;
          break;
        }
      }
      if (endIdx > i) {
        let curKey = "";
        let curVal = "";
        for (let j = i + 1; j < endIdx; j++) {
          const raw = lines[j];
          const m = raw.match(/^([A-Za-z0-9_-]+)\s*:\s*(.*)$/);
          if (m) {
            if (curKey) fmEntries.push({ k: curKey, v: curVal.trim() });
            curKey = m[1];
            curVal = m[2].replace(/^['">|-]\s*/, "").replace(/['"]$/, "");
          } else if (curKey && raw.trim()) {
            curVal += " " + raw.trim();
          }
        }
        if (curKey) fmEntries.push({ k: curKey, v: curVal.trim() });
        i = endIdx + 1;
      }
    }

    const out = [];
    const allMeta = headerMeta.concat(fmEntries);
    if (allMeta.length > 0) {
      const summaryLabel = state.lang === "en"
        ? `Frontmatter & Metadata (${allMeta.length})`
        : `元信息与 Frontmatter（${allMeta.length}）`;
      out.push(`
        <details class="md-fm">
          <summary>${uiIcon("layers", 12)}<span>${esc(summaryLabel)}</span></summary>
          <div class="md-fm-grid">
            ${allMeta.map((m) => `<div class="md-fm-item"><span class="md-fm-k">${esc(m.k)}</span><span class="md-fm-v">${esc(m.v)}</span></div>`).join("")}
          </div>
        </details>
      `);
    }

    let inUl = false;
    let inOl = false;
    const closeLists = () => {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (inOl) { out.push("</ol>"); inOl = false; }
    };

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        closeLists();
        i++;
        continue;
      }

      // Fenced code block
      const fence = trimmed.match(/^```([A-Za-z0-9_+-]*)/);
      if (fence) {
        closeLists();
        const lang = fence[1] || "";
        const codeLines = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        out.push(
          `<div class="md-code-wrap">${lang ? `<div class="md-code-lang">${esc(lang)}</div>` : ""}<pre class="md-code"><code>${esc(codeLines.join("\n"))}</code></pre></div>`
        );
        continue;
      }

      // Organon Synapse / Immune footer banners
      if (trimmed.startsWith("[⚡") || trimmed.startsWith("[🛡️")) {
        closeLists();
        const isShield = trimmed.startsWith("[🛡️");
        out.push(`<div class="md-banner ${isShield ? "shield" : "synapse"}">${uiIcon(isShield ? "shield" : "bolt", 13)}<span>${esc(trimmed.replace(/^\[(?:⚡|🛡️)\s*/, "").replace(/\]$/, ""))}</span></div>`);
        i++;
        continue;
      }

      // Horizontal rule
      if (/^(?:---+|\*\*\*+)$/.test(trimmed)) {
        closeLists();
        out.push('<hr class="md-hr" />');
        i++;
        continue;
      }

      // Headings
      const hm = line.match(/^(#{1,4})\s+(.+)$/);
      if (hm) {
        closeLists();
        const lvl = Math.min(4, hm[1].length);
        out.push(`<h${lvl + 1} class="md-h md-h${lvl}">${renderInlineMd(hm[2].trim())}</h${lvl + 1}>`);
        i++;
        continue;
      }

      // Blockquote
      if (trimmed.startsWith(">")) {
        closeLists();
        const bq = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          bq.push(lines[i].trim().replace(/^>\s?/, ""));
          i++;
        }
        out.push(`<blockquote class="md-quote">${bq.map(renderInlineMd).join("<br/>")}</blockquote>`);
        continue;
      }

      // Unordered list
      const ulm = line.match(/^\s*[-*+]\s+(.+)$/);
      if (ulm) {
        if (inOl) { out.push("</ol>"); inOl = false; }
        if (!inUl) { out.push('<ul class="md-list">'); inUl = true; }
        out.push(`<li>${renderInlineMd(ulm[1])}</li>`);
        i++;
        continue;
      }

      // Ordered list
      const olm = line.match(/^\s*\d+\.\s+(.+)$/);
      if (olm) {
        if (inUl) { out.push("</ul>"); inUl = false; }
        if (!inOl) { out.push('<ol class="md-list">'); inOl = true; }
        out.push(`<li>${renderInlineMd(olm[1])}</li>`);
        i++;
        continue;
      }

      // Paragraph
      closeLists();
      const para = [trimmed];
      i++;
      while (i < lines.length) {
        const nxt = lines[i].trim();
        if (!nxt || /^(#{1,4}\s|```|>|[-*+]\s|\d+\.\s|---+|\*\*\*+|\[⚡|\[🛡️)/.test(nxt)) break;
        para.push(nxt);
        i++;
      }
      out.push(`<p class="md-p">${renderInlineMd(para.join(" "))}</p>`);
    }

    closeLists();
    return `<div class="md-view">${out.join("")}</div>`;
  }
