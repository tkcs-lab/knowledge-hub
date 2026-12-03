import { h, clear, fmt, when } from "/static/dom.js";

const WORDS = { ok: "Working", warn: "Degraded", fail: "Down", "n/a": "Not used" };
const CLASSES = { ok: "ok", warn: "warn", fail: "fail", "n/a": "na" };
const CHECKS = {
  database: "Database",
  hub: "Hub",
  indexed: "Search index",
  embeddings: "Embeddings",
  directory: "Directory",
};
const KEY_STATUS = { moved: "moved in" };

function badge(status, name) {
  const state = WORDS[status] ? status : "fail";
  return h("li", { class: "badge " + CLASSES[state] }, h("span", {}, name), h("span", {}, WORDS[state]));
}

function statusBlock(status) {
  if (!status) {
    return null;
  }
  const items = [badge(status.overall, "Overall")];
  for (const check of status.checks || []) {
    items.push(badge(check.status, CHECKS[check.id] || check.id));
  }
  return h("ul", { class: "badges", "aria-label": "Status" }, items);
}

function table(headers, rows) {
  return h(
    "table",
    {},
    h("thead", {}, h("tr", {}, headers.map((t) => h("th", {}, t)))),
    h("tbody", {}, rows)
  );
}

function sourceRow(rec) {
  const url = typeof rec.workflow_url === "string" ? rec.workflow_url : "";
  const flow = url.startsWith("https://")
    ? h("a", { href: url, rel: "noopener noreferrer" }, "Workflow")
    : "";
  const status = KEY_STATUS[rec.key_status] || rec.key_status;
  return h(
    "tr",
    {},
    h("td", {}, rec.source),
    h("td", {}, rec.key_name || ""),
    h("td", {}, flow),
    h("td", {}, status),
    h("td", {}, fmt(rec.live)),
    h("td", {}, fmt(rec.outdated)),
    h("td", {}, when(rec.last_at))
  );
}

function t3Block(group) {
  const records = group.t3.records || [];
  const datasets = group.t3.datasets || [];
  const parts = [h("h4", {}, "T3 raw data")];
  if (!records.length && !datasets.length) {
    parts.push(h("p", { class: "muted" }, "No sources yet."));
  }
  if (records.length) {
    parts.push(
      table(["Source", "Key", "Workflow", "Key status", "Live", "Outdated", "Last stored"], records.map(sourceRow))
    );
  }
  if (datasets.length) {
    parts.push(
      table(
        ["Dataset", "Description", "Last sync"],
        datasets.map((d) =>
          h(
            "tr",
            {},
            h("td", {}, d.title || d.name),
            h("td", {}, d.description || ""),
            h("td", {}, d.last_sync ? when(d.last_sync.finished_at) : "never")
          )
        )
      )
    );
  }
  return h("div", { class: "source-block" }, parts);
}

function docsBlock(title, rows) {
  const body = rows.length
    ? table(
        ["Repository", "Documents", "Last indexed"],
        rows.map((r) => h("tr", {}, h("td", {}, r.repo), h("td", {}, fmt(r.documents)), h("td", {}, when(r.last_document_at))))
      )
    : h("p", { class: "muted" }, "None.");
  return h("div", { class: "source-block" }, h("h4", {}, title), body);
}

function groupSources(group) {
  return h(
    "section",
    { class: "card" },
    h("h3", {}, group.group),
    docsBlock("T0 documents", [group.t0]),
    docsBlock("T0a technical documents", group.t0a || []),
    t3Block(group)
  );
}

async function load(root) {
  let overview;
  let sources;
  try {
    overview = await window.api("GET", "/api/user/overview");
    sources = overview.held && overview.held.length ? await window.api("GET", "/api/user/sources") : { groups: [] };
  } catch (err) {
    clear(root);
    root.appendChild(h("p", { class: "error" }, err.message));
    return;
  }
  clear(root);
  root.appendChild(h("h2", {}, "Overview"));
  if (!overview.held || !overview.held.length) {
    root.appendChild(h("p", {}, "You hold no group yet. Ask an administrator to add you."));
    return;
  }
  const status = statusBlock(overview.status);
  if (status) {
    root.appendChild(status);
  }
  root.appendChild(h("h3", {}, "Labels"));
  root.appendChild(
    table(
      ["Name", "Description", "Documents"],
      overview.labels.map((l) => h("tr", {}, h("td", {}, l.name), h("td", {}, l.description), h("td", {}, fmt(l.documents))))
    )
  );
  root.appendChild(h("h3", {}, "Groups"));
  root.appendChild(
    table(
      ["Group", "Repository", "Approvers", "Yours"],
      overview.groups.map((g) =>
        h(
          "tr",
          {},
          h("td", {}, g.name),
          h("td", {}, g.repo),
          h("td", {}, g.approvers.map((a) => a.login || a.email).join(", ")),
          h("td", {}, g.held ? "yours" : "")
        )
      )
    )
  );
  root.appendChild(h("h3", {}, "Sources"));
  for (const group of sources.groups) {
    root.appendChild(groupSources(group));
  }
}

window.panelTabs = window.panelTabs || {};
window.panelTabs.overview = (root) => load(root);
