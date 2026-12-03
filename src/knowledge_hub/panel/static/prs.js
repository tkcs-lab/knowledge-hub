import { h, clear, when } from "/static/dom.js";
import { confirmButton } from "/static/ops.js";
import { parse, render } from "/static/md.js";

const DONE = { merge: "Accepted", close: "Declined", withdraw: "Withdrawn" };
const NO_ACCOUNT = "You have no account in the document store for your login. Ask an administrator.";
let notice = "";

function errorLine(err) {
  return h("p", { class: "error error-text" }, err.message);
}

function openRequest(item) {
  window.location.hash = "#/request/" + encodeURIComponent(item.repo) + "/" + item.number;
}

function table(title, items) {
  const rows = items.map((item) => {
    const tr = h(
      "tr",
      { class: "clickable", tabindex: "0" },
      h("td", {}, item.group),
      h("td", {}, h("button", { type: "button", class: "link" }, item.title)),
      h("td", {}, item.kind === "deletion" ? "Deletion" : "Change"),
      h("td", {}, item.requested_by),
      h("td", {}, when(item.updated_at))
    );
    tr.addEventListener("click", () => openRequest(item));
    tr.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        openRequest(item);
      }
    });
    return tr;
  });
  return h(
    "div",
    { class: "source-block" },
    h("h3", {}, title),
    items.length
      ? h(
          "table",
          {},
          h("thead", {}, h("tr", {}, ["Group", "Title", "Kind", "Requested by", "Updated"].map((t) => h("th", {}, t)))),
          h("tbody", {}, rows)
        )
      : h("p", { class: "muted" }, "None.")
  );
}

async function showList(root) {
  clear(root);
  root.appendChild(h("h2", {}, "Requests"));
  if (notice) {
    root.appendChild(h("p", { class: "notice", role: "status" }, notice));
    notice = "";
  }
  let data;
  try {
    data = await window.api("GET", "/api/user/requests");
  } catch (err) {
    root.appendChild(errorLine(err));
    return;
  }
  if (data.truncated) {
    root.appendChild(h("p", { class: "muted" }, "Only the first open requests of each group are shown."));
  }
  if (data.account && data.account.login === null && data.to_approve.length) {
    root.appendChild(h("p", { class: "muted" }, NO_ACCOUNT));
  }
  root.appendChild(table("Asked by me", data.mine));
  root.appendChild(table("Waiting for my approval", data.to_approve));
}

function diffView(diff) {
  const pre = h("pre", { class: "diff" });
  for (const line of String(diff || "").split("\n")) {
    let cls = "";
    if (line.startsWith("@@") || line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ")) {
      cls = "diff-hunk";
    } else if (line.startsWith("+")) {
      cls = "diff-add";
    } else if (line.startsWith("-")) {
      cls = "diff-del";
    }
    pre.appendChild(h("span", { class: cls }, line + "\n"));
  }
  return pre;
}

function backToList(root) {
  if (window.location.hash === "#/requests") {
    showList(root);
  } else {
    window.location.hash = "#/requests";
  }
}

function actionBar(root, repo, number, item, mine, status) {
  const base = `/api/user/requests/${encodeURIComponent(repo)}/${encodeURIComponent(number)}`;
  const comment = h("textarea", { name: "comment", maxlength: 1000, rows: 3, "aria-label": "Comment (optional)" });
  const act = async (kind) => {
    status.textContent = "";
    try {
      if (kind === "merge") {
        await window.api("POST", base + "/merge", { head_sha: item.head_sha });
      } else {
        await window.api("POST", base + "/close", { comment: comment.value });
      }
    } catch (err) {
      status.textContent = err.message;
      status.className = "error error-text";
      return;
    }
    notice = DONE[kind];
    backToList(root);
  };
  const buttons = [];
  const needsComment = [];
  if (item.actions && item.actions.merge) {
    buttons.push(confirmButton("Accept", () => act("merge")));
  }
  if (item.actions && item.actions.close) {
    if (mine) {
      buttons.push(confirmButton("Withdraw", () => act("withdraw")));
    } else if (item.can_merge) {
      buttons.push(confirmButton("Decline", () => act("close")));
    }
    needsComment.push(h("label", { class: "field" }, h("span", {}, "Comment (optional)"), comment));
  }
  return h("div", { class: "actions-block" }, needsComment, h("div", { class: "actions" }, buttons));
}

async function showDetail(root, repo, number) {
  clear(root);
  const back = h("button", { type: "button" }, "Back to requests");
  back.addEventListener("click", () => backToList(root));
  root.appendChild(back);
  let item;
  let me;
  try {
    item = await window.api("GET", `/api/user/requests/${encodeURIComponent(repo)}/${encodeURIComponent(number)}`);
    me = await window.api("GET", "/api/me");
  } catch (err) {
    root.appendChild(errorLine(err));
    return;
  }
  const mine = String(item.requested_by).toLowerCase() === String(me.email).toLowerCase();
  const status = h("p", { class: "op-status", role: "status" });
  root.appendChild(h("h2", {}, item.title));
  root.appendChild(
    h(
      "ul",
      { class: "doc-meta" },
      h("li", {}, "Group: " + item.group),
      h("li", {}, "Kind: " + (item.kind === "deletion" ? "Deletion" : "Change")),
      h("li", {}, "Requested by: " + item.requested_by),
      h("li", {}, "Updated: " + when(item.updated_at))
    )
  );
  if (item.summary) {
    root.appendChild(h("p", {}, item.summary));
  }
  if (item.blocked) {
    root.appendChild(h("p", { class: "banner" }, item.blocked));
  }
  root.appendChild(h("h3", {}, "Changes"));
  root.appendChild(diffView(item.diff));
  if (item.diff_truncated) {
    root.appendChild(h("p", { class: "muted" }, "The change is cut here because it is long."));
  }
  if (typeof item.new_text === "string") {
    root.appendChild(h("h3", {}, "New document"));
    root.appendChild(h("article", { class: "viewer" }, render(parse(item.new_text), h)));
  }
  root.appendChild(actionBar(root, repo, number, item, mine, status));
  root.appendChild(status);
}

window.panelTabs = window.panelTabs || {};
window.panelTabs.requests = (root, params) =>
  params && params.length === 2 ? showDetail(root, params[0], params[1]) : showList(root);
