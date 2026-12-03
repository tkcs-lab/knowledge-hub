import { h, clear } from "/static/dom.js";
import { BUSY_MESSAGE } from "/static/ops.js";
import "/static/labels.js";
import "/static/groups.js";
import "/static/repos.js";
import "/static/datasets.js";
import "/static/pipeline.js";
import "/static/health.js";
import "/static/dash.js";
import "/static/md.js";
import "/static/docs.js";
import "/static/prs.js";

function signIn() {
  try {
    sessionStorage.setItem("kh_hash", window.location.hash);
  } catch (err) {
    // storage may be unavailable; the person lands on the default page after sign-in
  }
  window.location.href = "/auth/login";
}

export async function api(method, path, body) {
  const init = { method, headers: {}, credentials: "same-origin" };
  if (method !== "GET") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body === undefined ? {} : body);
  }
  const resp = await fetch(path, init);
  let data = null;
  if (resp.status !== 204) {
    try {
      data = await resp.json();
    } catch (err) {
      data = null;
    }
  }
  if (resp.status === 401 || (data && data.error === "reauth")) {
    signIn();
    throw new Error("unauthorized");
  }
  if (!resp.ok) {
    const detail = data && (data.detail || data.error);
    if ((resp.status === 409 && !(data && data.detail)) || (data && data.error === "busy")) {
      throw new Error(BUSY_MESSAGE);
    }
    throw new Error(detail || "request failed (" + resp.status + ")");
  }
  return data;
}

window.api = api;
window.panelTabs = window.panelTabs || {};

const USER_TABS = ["requests", "documents", "overview"];
const ADMIN_TABS = ["groups", "labels", "repos", "datasets", "pipeline", "health"];
const DEFAULT_HASH = "#/requests";
const main = document.querySelector("main");
const sections = {};
let known = USER_TABS.slice();

function addSections(names) {
  for (const name of names) {
    const section = document.createElement("section");
    section.id = "tab-" + name;
    section.hidden = true;
    main.appendChild(section);
    sections[name] = section;
  }
}

// Returns {tab, params} for a hash, or null when it names nothing known.
function parse(hash) {
  let parts;
  try {
    parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  } catch (err) {
    return hash === DEFAULT_HASH ? null : parse(DEFAULT_HASH);
  }
  if (!parts.length) {
    return parse(DEFAULT_HASH);
  }
  const [head, ...rest] = parts;
  if (head === "request" && rest.length === 2) {
    return { tab: "requests", params: rest };
  }
  if (head === "document" && rest.length === 1) {
    return { tab: "documents", params: rest };
  }
  if (head === "admin" && rest.length === 1 && ADMIN_TABS.includes(rest[0])) {
    return { tab: rest[0], params: [] };
  }
  if (USER_TABS.includes(head) && !rest.length) {
    return { tab: head, params: [] };
  }
  return null;
}

function show(tab, params) {
  if (!known.includes(tab)) {
    return;
  }
  for (const name of known) {
    sections[name].hidden = name !== tab;
  }
  for (const button of document.querySelectorAll("nav button[data-tab]")) {
    button.setAttribute("aria-selected", button.dataset.tab === tab ? "true" : "false");
  }
  const open = window.panelTabs[tab];
  if (open) {
    open(sections[tab], params);
  } else {
    clear(sections[tab]);
  }
}

function route() {
  const found = parse(window.location.hash) || parse(DEFAULT_HASH);
  show(found.tab, found.params);
}

function hashFor(tab) {
  return ADMIN_TABS.includes(tab) ? "#/admin/" + tab : "#/" + tab;
}

document.getElementById("signout").addEventListener("click", async () => {
  try {
    await api("POST", "/api/logout", {});
  } finally {
    window.location.href = "/auth/login";
  }
});

async function start() {
  let me;
  try {
    me = await api("GET", "/api/me");
  } catch (err) {
    return;
  }
  document.getElementById("me").textContent = me.email;
  addSections(USER_TABS);
  if (me.is_admin === true) {
    known = USER_TABS.concat(ADMIN_TABS);
    addSections(ADMIN_TABS);
    document.getElementById("admin-nav").hidden = false;
  }
  for (const button of document.querySelectorAll("nav button[data-tab]")) {
    if (known.includes(button.dataset.tab)) {
      button.addEventListener("click", () => {
        const next = hashFor(button.dataset.tab);
        if (window.location.hash === next) {
          route();
        } else {
          window.location.hash = next;
        }
      });
    } else {
      button.remove();
    }
  }
  try {
    const stored = sessionStorage.getItem("kh_hash");
    if (stored !== null) {
      sessionStorage.removeItem("kh_hash");
      if (stored) {
        window.location.hash = stored;
      }
    }
  } catch (err) {
    // no stored location
  }
  window.addEventListener("hashchange", route);
  route();
}

start();
