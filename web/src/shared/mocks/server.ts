import { setupServer } from "msw/node";
import { adminHandlers } from "./admin-handlers";
import { handlers } from "./handlers";

/** The msw node server for vitest. */
export const server = setupServer(...handlers);
export const adminServer = setupServer(...adminHandlers);
