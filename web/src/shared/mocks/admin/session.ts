import { http, HttpResponse } from "msw";
import type { components } from "../../api/admin-schema";
import previewableOps from "./previewableOps.json";
import { uiConfig } from "../hub/session";

type AdminMe = components["schemas"]["AdminMe"];
type UiConfig = components["schemas"]["UiConfigAnswer"];

export const adminMe: AdminMe = { email: "admin@example.com", config_sha256: "0".repeat(64), previewable_ops: previewableOps };

export const handlers = [
  http.get("*/api/me", () => HttpResponse.json(adminMe)),
  http.get("*/api/ui/config", () => HttpResponse.json(uiConfig satisfies UiConfig)),
];
