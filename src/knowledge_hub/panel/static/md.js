// A small, inert Markdown subset. parse(text) returns plain data; render(blocks, h) builds elements with the
// given element function. The parser is line based and scans with indexOf; it never builds markup from text.
const MAX_CHARS = 500000;
const MAX_URL = 2000;
const SCHEMES = ["https://", "http://", "mailto:"];

function allowedUrl(url) {
  if (url.length === 0 || url.length > MAX_URL) {
    return false;
  }
  for (let i = 0; i < url.length; i++) {
    const c = url.charCodeAt(i);
    if (c <= 32 || c === 127) {
      return false;
    }
  }
  return SCHEMES.some((s) => url.startsWith(s));
}

function pushText(out, text) {
  if (!text) {
    return;
  }
  const last = out[out.length - 1];
  if (last && last.t === "text") {
    last.text += text;
  } else {
    out.push({ t: "text", text });
  }
}

// Inline scan. Every closer search goes through find(), which remembers the last hit or miss per marker, so
// the whole scan stays linear in the input length.
function parseInline(src) {
  const out = [];
  const memo = new Map();
  function find(marker, from) {
    const m = memo.get(marker);
    if (m && m.from <= from && (m.at === -1 || m.at >= from)) {
      return m.at;
    }
    const at = src.indexOf(marker, from);
    memo.set(marker, { from, at });
    return at;
  }
  let start = 0;
  let i = 0;
  const n = src.length;
  while (i < n) {
    const ch = src[i];
    if (ch !== "`" && ch !== "*" && ch !== "[" && ch !== "!") {
      i++;
      continue;
    }
    let consumed = 0;
    let node = null;
    let plain = null;
    if (ch === "`") {
      const end = find("`", i + 1);
      if (end > i + 1) {
        node = { t: "code", text: src.slice(i + 1, end) };
        consumed = end + 1 - i;
      }
    } else if (ch === "*") {
      if (src[i + 1] === "*") {
        const end = find("**", i + 2);
        if (end > i + 2) {
          node = { t: "b", text: src.slice(i + 2, end) };
          consumed = end + 2 - i;
        }
      } else {
        const end = find("*", i + 1);
        if (end > i + 1) {
          node = { t: "i", text: src.slice(i + 1, end) };
          consumed = end + 1 - i;
        }
      }
    } else {
      const image = ch === "!";
      const open = image ? i + 1 : i;
      if (src[open] === "[") {
        const close = find("]", open + 1);
        if (close > open + 1 && src[close + 1] === "(") {
          const end = find(")", close + 2);
          if (end > close + 2) {
            const label = src.slice(open + 1, close);
            const url = src.slice(close + 2, end);
            consumed = end + 1 - i;
            if (!image && allowedUrl(url)) {
              node = { t: "a", text: label, href: url };
            } else {
              plain = label;
            }
          }
        }
      }
    }
    if (consumed === 0) {
      i++;
      continue;
    }
    pushText(out, src.slice(start, i));
    if (node) {
      out.push(node);
    } else {
      pushText(out, plain);
    }
    i += consumed;
    start = i;
  }
  pushText(out, src.slice(start));
  return out;
}

function headingLevel(line) {
  let n = 0;
  while (n < line.length && line[n] === "#") {
    n++;
  }
  return n >= 1 && n <= 6 && line[n] === " " ? n : 0;
}

function bulletText(line) {
  return (line[0] === "-" || line[0] === "*") && line[1] === " " ? line.slice(2) : null;
}

function orderedText(line) {
  let n = 0;
  while (n < line.length && line.charCodeAt(n) >= 48 && line.charCodeAt(n) <= 57) {
    n++;
  }
  return n > 0 && n <= 9 && line[n] === "." && line[n + 1] === " " ? line.slice(n + 2) : null;
}

function startsBlock(line) {
  return (
    line.startsWith("```") ||
    headingLevel(line) > 0 ||
    line.trim() === "---" ||
    line.startsWith(">") ||
    bulletText(line) !== null ||
    orderedText(line) !== null
  );
}

export function parse(text) {
  const source = typeof text === "string" ? text : "";
  if (source.length > MAX_CHARS) {
    return [{ t: "raw", text: source }];
  }
  const lines = source.split("\n").map((l) => (l.endsWith("\r") ? l.slice(0, -1) : l));
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim() === "") {
      i++;
    } else if (line.startsWith("```")) {
      const body = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) {
        body.push(lines[i]);
        i++;
      }
      i++;
      blocks.push({ t: "code", text: body.join("\n") });
    } else if (headingLevel(line) > 0) {
      const level = headingLevel(line);
      blocks.push({ t: "h", level, inline: parseInline(line.slice(level + 1).trim()) });
      i++;
    } else if (line.trim() === "---") {
      blocks.push({ t: "hr" });
      i++;
    } else if (line.startsWith(">")) {
      const parts = [];
      while (i < lines.length && lines[i].startsWith(">")) {
        parts.push(lines[i].slice(lines[i][1] === " " ? 2 : 1).trim());
        i++;
      }
      blocks.push({ t: "quote", inline: parseInline(parts.join(" ").trim()) });
    } else if (bulletText(line) !== null || orderedText(line) !== null) {
      const ordered = bulletText(line) === null;
      const items = [];
      while (i < lines.length) {
        const item = ordered ? orderedText(lines[i]) : bulletText(lines[i]);
        if (item === null) {
          break;
        }
        items.push(parseInline(item.trim()));
        i++;
      }
      blocks.push({ t: ordered ? "ol" : "ul", items });
    } else {
      const parts = [];
      while (i < lines.length && lines[i].trim() !== "" && (parts.length === 0 || !startsBlock(lines[i]))) {
        parts.push(lines[i].trim());
        i++;
      }
      blocks.push({ t: "p", inline: parseInline(parts.join(" ")) });
    }
  }
  return blocks;
}

function renderInline(nodes, h) {
  return nodes.map((n) => {
    if (n.t === "code") {
      return h("code", {}, n.text);
    }
    if (n.t === "b") {
      return h("strong", {}, n.text);
    }
    if (n.t === "i") {
      return h("em", {}, n.text);
    }
    if (n.t === "a" && allowedUrl(n.href)) {
      return h("a", { href: n.href, rel: "noopener noreferrer" }, n.text);
    }
    return n.text;
  });
}

const HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"];

export function render(blocks, h) {
  const root = h("div", { class: "md" });
  for (const b of blocks) {
    let el = null;
    if (b.t === "h") {
      const tag = HEADINGS[Math.min(Math.max(Number(b.level) || 1, 1), 6) - 1];
      el = h(tag, {}, renderInline(b.inline, h));
    } else if (b.t === "p") {
      el = h("p", {}, renderInline(b.inline, h));
    } else if (b.t === "ul" || b.t === "ol") {
      el = h(b.t, {}, b.items.map((item) => h("li", {}, renderInline(item, h))));
    } else if (b.t === "code") {
      el = h("pre", {}, h("code", {}, b.text));
    } else if (b.t === "raw") {
      el = h("pre", {}, b.text);
    } else if (b.t === "quote") {
      el = h("blockquote", {}, renderInline(b.inline, h));
    } else if (b.t === "hr") {
      el = h("hr", {});
    }
    if (el) {
      root.appendChild(el);
    }
  }
  return root;
}
