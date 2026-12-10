import { setupWorker } from "msw/browser";
import { adminHandlers } from "./admin-handlers";
import { handlers } from "./handlers";

/** The msw worker; the admin build gets the admin handlers. */
export const worker = setupWorker(...(import.meta.env.MODE === "admin-mock" ? adminHandlers : handlers));

export async function startMocks(): Promise<void> {
  await worker.start({ quiet: true, serviceWorker: { url: "/mockServiceWorker.js" } });
}
