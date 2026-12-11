import type { RequestHandler } from "msw";

const modules = import.meta.glob<{ handlers: RequestHandler[] }>("./hub/*.ts", { eager: true });

/** Every `export const handlers` of `hub/*.ts`. */
export const handlers: RequestHandler[] = Object.values(modules).flatMap((m) => m.handlers ?? []);
