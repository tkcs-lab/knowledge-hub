import type { RequestHandler } from "msw";

const modules = import.meta.glob<{ handlers: RequestHandler[] }>("./admin/*.ts", { eager: true });

/** Every `export const handlers` of `admin/*.ts`. */
export const adminHandlers: RequestHandler[] = Object.values(modules).flatMap((m) => m.handlers ?? []);
