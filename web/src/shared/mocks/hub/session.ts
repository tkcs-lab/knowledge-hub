import { http, HttpResponse } from "msw";
import type { components } from "../../api/schema";

type Me = components["schemas"]["Me"];
type UiConfig = components["schemas"]["UiConfigAnswer"];

export type MockPerson = "reader" | "approver" | "admin";

const base: Me = {
  email: "reader@example.com",
  groups: ["sales"],
  approver_groups: [],
  admin: false,
  admin_url: null,
  csrf: "mock-csrf-token",
  datasets: [],
  session_expires_at: "2030-01-01T00:00:00Z",
  zone: "public",
};

export const people: Record<MockPerson, Me> = {
  reader: base,
  approver: { ...base, email: "approver@example.com", approver_groups: ["sales"] },
  admin: { ...base, email: "admin@example.com", admin: true, admin_url: "https://kh-admin.example.com" },
};

export const uiConfig: UiConfig = {
  name: "Example Knowledge",
  short_name: "Knowledge",
  primary_color: "#285B86",
  secondary_color: "#176958",
  default_theme: "auto",
  welcome_title: "Corporate knowledge in one place",
  welcome_text: "Find, read and trust what the company knows.",
  logo_url: null,
  icon_url: null,
  favicon_url: null,
  font_family: "",
  font_url: null,
  facets: [
    { prefix: "product:", title: "Products" },
    { prefix: "region:", title: "Regions" },
    { prefix: "topic:", title: "Topics" },
  ],
};

export function currentPerson(): MockPerson {
  try {
    const v = localStorage.getItem("kh-mock-person");
    if (v === "reader" || v === "approver" || v === "admin") return v;
  } catch {
    // no storage: the reader
  }
  return "reader";
}

/** `kh-mock-zone` = `local` shows the local instance (confidentiality marks and filter). */
export function currentZone(): Me["zone"] {
  try {
    return localStorage.getItem("kh-mock-zone") === "local" ? "local" : "public";
  } catch {
    return "public";
  }
}

export const handlers = [
  http.get("*/api/v1/me", () => HttpResponse.json({ ...people[currentPerson()], zone: currentZone() })),
  http.get("*/api/v1/ui/config", () => HttpResponse.json(uiConfig)),
];
