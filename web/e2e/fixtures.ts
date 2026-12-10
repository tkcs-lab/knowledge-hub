import AxeBuilder from "@axe-core/playwright";
import { expect, test as base, type Page } from "@playwright/test";

export type Person = "reader" | "approver" | "admin";
export type Theme = "light" | "dark";

/** A fixed nonce: the page is served by `vite preview`, which adds no CSP, so the fixture adds the one of 3.12. */
export const NONCE = "a2gtZTJlLWZpeGVkLW5vbmNl";

/** The policy of `web/static.py` (3.12) with the fixed nonce. */
export const CSP = [
  "default-src 'none'",
  "script-src 'self'",
  `style-src 'self' 'nonce-${NONCE}'`,
  "img-src 'self' blob: data:",
  "font-src 'self'",
  "connect-src 'self'",
  "worker-src 'self' blob:",
  "frame-ancestors 'none'",
  "base-uri 'none'",
  "form-action 'self'",
  "require-trusted-types-for 'script'",
  "trusted-types pdfjs default",
].join("; ");

export const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"];

interface Options {
  /** The mock person (`kh-mock-person` in localStorage). */
  person: Person;
  /** The stored colour scheme (`kh-theme`). */
  theme: Theme;
  /** Console messages a test expects (for example the browser's note about a 404 it provokes). */
  expectedConsole: RegExp[];
}

interface Fixtures {
  /** Problems seen so far: console messages, page errors and CSP or Trusted Types violations. */
  problems: string[];
}

export const test = base.extend<Options & Fixtures>({
  person: ["reader", { option: true }],
  theme: ["light", { option: true }],
  expectedConsole: [[], { option: true }],
  problems: [[], { option: false }],

  page: async ({ page, person, theme, expectedConsole }, use) => {
    const problems: string[] = [];
    const known = (text: string) => expectedConsole.some((re) => re.test(text));

    page.on("console", (m) => {
      if (!known(m.text())) problems.push(`console.${m.type()}: ${m.text()}`);
    });
    page.on("pageerror", (e) => problems.push(`pageerror: ${e.message} ${e.stack ?? ""}`));
    await page.exposeFunction("__khViolation", (text: string) => problems.push(`securitypolicyviolation: ${text}`));
    await page.addInitScript(
      ([p, t]) => {
        try {
          localStorage.setItem("kh-mock-person", p);
          localStorage.setItem("kh-theme", t);
        } catch {
          // no storage: the defaults
        }
        // Mock builds only: msw registers /mockServiceWorker.js, a script URL that the app's default
        // policy refuses. Create the default policy first (the app keeps an existing one), allow just
        // that URL and refuse every HTML and script string like the app's policy does.
        const tt = (window as unknown as { trustedTypes?: { createPolicy: (n: string, o?: object) => unknown } }).trustedTypes;
        const refuse = (): never => {
          throw new Error("Trusted Types: blocked");
        };
        try {
          const create = tt?.createPolicy.bind(tt);
          let own: unknown;
          if (tt && create) {
            own = create("default", {
            createHTML: refuse,
            createScript: refuse,
            createScriptURL: (u: string) => {
              if (new URL(u, location.href).pathname === "/mockServiceWorker.js") return u;
              return refuse();
            },
            });
            // The policy list has no allow-duplicates: hand the app's own request for "default" the existing one.
            tt.createPolicy = (name: string, options?: object) => (name === "default" ? own : create(name, options));
          }
        } catch {
          // exists already
        }
        document.addEventListener("securitypolicyviolation", (e) => {
          (window as unknown as { __khViolation: (s: string) => void }).__khViolation(
            `${e.violatedDirective} blocked ${e.blockedURI || "inline"} (${e.sample || ""})`,
          );
        });
      },
      [person, theme],
    );

    // The production policy on every HTML document, with a fixed nonce in the page.
    await page.route("**/*", async (route) => {
      if (route.request().resourceType() !== "document") return route.fallback();
      const response = await route.fetch();
      const type = response.headers()["content-type"] ?? "";
      if (!type.includes("text/html")) return route.fulfill({ response });
      const body = (await response.text()).replace(
        '<meta name="kh-style-nonce" content="">',
        `<meta name="kh-style-nonce" content="${NONCE}">`,
      );
      return route.fulfill({
        response,
        body,
        headers: { ...response.headers(), "content-security-policy": CSP, "content-length": String(Buffer.byteLength(body)) },
      });
    });

    await use(page);
    expect(problems, "console messages, page errors and CSP or Trusted Types violations").toEqual([]);
  },
});

export { expect };

/** Zero axe violations of the WCAG 2.2 AA tags (3.20) on the page as it is now. */
export async function expectNoAxeViolations(page: Page): Promise<void> {
  const result = await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze();
  const summary = result.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join(" | ")})`);
  expect(summary).toEqual([]);
}

/** The page is a document of the application: the heading the router focused is shown. */
export async function expectHeading(page: Page, name: string | RegExp): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}
