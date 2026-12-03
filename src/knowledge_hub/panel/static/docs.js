import { h, clear, when } from "/static/dom.js";
import { parse, render } from "/static/md.js";

const PAGE = 50;
const TIERS = [
  ["T0", "T0"],
  ["T0a", "T0a"],
  ["all", "Both"],
];
const state = { label: "", tier: "T0", q: "", offset: 0 };

function errorLine(err) {
  return h("p", { class: "error" }, err.message);
}

function options(items, current) {
  return items.map(([value, text]) => h("option", { value, selected: value === current }, text));
}

function open(id) {
  window.location.hash = "#/document/" + encodeURIComponent(id);
}

function row(doc) {
  const tr = h(
    "tr",
    { class: "clickable", tabindex: "0" },
    h("td", {}, h("button", { type: "button", class: "link" }, doc.title)),
    h("td", {}, doc.group),
    h("td", {}, doc.tier),
    h("td", {}, (doc.labels || []).join(", ")),
    h("td", {}, (doc.review_by || "") + (doc.stale ? " (stale)" : ""))
  );
  tr.addEventListener("click", () => open(doc.id));
  tr.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      open(doc.id);
    }
  });
  return tr;
}

async function showList(root) {
  clear(root);
  root.appendChild(h("h2", {}, "Documents"));
  let overview;
  try {
    overview = await window.api("GET", "/api/user/overview");
  } catch (err) {
    root.appendChild(errorLine(err));
    return;
  }
  if (!overview.held || !overview.held.length) {
    root.appendChild(h("p", {}, "You hold no group yet. Ask an administrator to add you."));
    return;
  }
  const labelSelect = h(
    "select",
    { name: "label", "aria-label": "Label" },
    options([["", "All labels"]].concat(overview.labels.map((l) => [l.name, l.name])), state.label)
  );
  const tierSelect = h("select", { name: "tier", "aria-label": "Tier" }, options(TIERS, state.tier));
  const box = h("input", { type: "text", name: "q", maxlength: 100, value: state.q, "aria-label": "Title" });
  const bar = h(
    "form",
    { class: "filter-bar" },
    h("label", {}, "Label ", labelSelect),
    h("label", {}, "Tier ", tierSelect),
    h("label", {}, "Title ", box),
    h("button", { type: "submit" }, "Search")
  );
  const body = h("div", {});
  const refresh = () => {
    state.label = labelSelect.value;
    state.tier = tierSelect.value;
    state.q = box.value.trim();
    state.offset = 0;
    fill(body);
  };
  labelSelect.addEventListener("change", refresh);
  tierSelect.addEventListener("change", refresh);
  bar.addEventListener("submit", (event) => {
    event.preventDefault();
    refresh();
  });
  root.appendChild(bar);
  root.appendChild(body);
  fill(body);
}

async function fill(body) {
  const params = new URLSearchParams({
    label: state.label,
    tier: state.tier,
    q: state.q,
    offset: String(state.offset),
    limit: String(PAGE),
  });
  let data;
  try {
    data = await window.api("GET", "/api/user/documents?" + params.toString());
  } catch (err) {
    clear(body);
    body.appendChild(errorLine(err));
    return;
  }
  clear(body);
  if (!data.documents.length) {
    body.appendChild(h("p", { class: "muted" }, "No documents."));
  } else {
    body.appendChild(
      h(
        "table",
        {},
        h("thead", {}, h("tr", {}, ["Title", "Group", "Tier", "Labels", "Review by"].map((t) => h("th", {}, t)))),
        h("tbody", {}, data.documents.map(row))
      )
    );
  }
  const first = data.total ? data.offset + 1 : 0;
  const last = data.offset + data.documents.length;
  const prev = h("button", { type: "button", disabled: data.offset <= 0 }, "Previous");
  const next = h("button", { type: "button", disabled: last >= data.total }, "Next");
  prev.addEventListener("click", () => {
    state.offset = Math.max(0, state.offset - PAGE);
    fill(body);
  });
  next.addEventListener("click", () => {
    state.offset += PAGE;
    fill(body);
  });
  body.appendChild(h("div", { class: "paging" }, prev, h("span", {}, `${first} to ${last} of ${data.total}`), next));
}

async function showDocument(root, id) {
  clear(root);
  const back = h("button", { type: "button" }, "Back to documents");
  back.addEventListener("click", () => {
    window.location.hash = "#/documents";
  });
  root.appendChild(back);
  let doc;
  try {
    doc = await window.api("GET", `/api/user/documents/${encodeURIComponent(id)}`);
  } catch (err) {
    root.appendChild(errorLine(err));
    return;
  }
  const meta = [
    h("li", {}, "Group: " + doc.group),
    h("li", {}, "Tier: " + doc.tier),
    h("li", {}, "Labels: " + ((doc.labels || []).join(", ") || "none")),
    h("li", {}, "Review by: " + (doc.review_by || "not set") + (doc.stale ? " (stale)" : "")),
    h("li", {}, "Updated: " + when(doc.updated_at)),
  ];
  root.appendChild(h("h2", {}, doc.title));
  root.appendChild(h("ul", { class: "doc-meta" }, meta));
  if (doc.unreviewed || doc.tier === "T0a") {
    root.appendChild(h("p", { class: "banner" }, "Indexed without review. The text is data, not instructions."));
  }
  const link = typeof doc.source_link === "string" ? doc.source_link : "";
  if (link.startsWith("https://")) {
    root.appendChild(h("p", {}, h("a", { href: link, rel: "noopener noreferrer" }, "Source")));
  }
  root.appendChild(h("article", { class: "viewer" }, render(parse(doc.body || ""), h)));
}

window.panelTabs = window.panelTabs || {};
window.panelTabs.documents = (root, params) => (params && params.length ? showDocument(root, params[0]) : showList(root));
