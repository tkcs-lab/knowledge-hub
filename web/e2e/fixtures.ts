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
        // that URL and refuse markup and script strings like the app's policy does.
        const tt = (window as unknown as { trustedTypes?: { createPolicy: (n: string, o?: object) => unknown } }).trustedTypes;
        const refuse = (): never => {
          throw new Error("Trusted Types: blocked");
        };
        // The same rule as the app's policy: text without "<" cannot create markup.
        const textOnly = (s: string): string => (s.includes("<") ? refuse() : s);
        try {
          const create = tt?.createPolicy.bind(tt);
          let own: unknown;
          if (tt && create) {
            own = create("default", {
            createHTML: textOnly,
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
  expect(await axeViolations(page)).toEqual([]);
}

/** The axe violations of the page as one line each (rule, help, the first three elements). */
export async function axeViolations(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page: page as unknown as ConstructorParameters<typeof AxeBuilder>[0]['page'] }).withTags(AXE_TAGS).analyze();
  return result.violations.map(
    (v) => `${v.id}: ${v.help} [${v.nodes.length} elements, e.g. ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join(" | ")}]`,
  );
}

/** The page is a document of the application: the heading the router focused is shown. */
export async function expectHeading(page: Page, name: string | RegExp): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

/** The ids of the mock catalog (hub/catalog.ts and hub/document.ts). */
export const PDF_DOC = "00000000-0000-4000-8000-000000000017";
export const MARKDOWN_DOC = "00000000-0000-4000-8000-000000000002";
export const SUPERSEDED_DOC = "00000000-0000-4000-8000-000000000008";
export const FINANCE_DOC = "00000000-0000-4000-8000-0000000000f1";
export const REVIEW_PLAIN = "11111111-1111-4111-8111-111111111111";
export const REVIEW_DEGRADED = "33333333-3333-4333-8333-333333333333";

/** The navigation list is behind the burger button on a phone. */
export async function openNavigation(page: Page): Promise<void> {
  // The navigation is rendered once the person is known.
  await page.getByRole("navigation", { name: "Main" }).waitFor({ state: "attached" });
  const burger = page.getByRole("button", { name: "Navigation" });
  if (await burger.isVisible()) {
    if ((await burger.getAttribute("aria-expanded")) !== "true") await burger.click();
  }
}

/** Keyboard only: press Tab (or Shift+Tab) until the element has focus (at most `max` presses). */
export async function tabTo(
  page: Page,
  target: ReturnType<Page["locator"]>,
  max = 80,
  key: "Tab" | "Shift+Tab" = "Tab",
): Promise<void> {
  for (let i = 0; i < max; i++) {
    if (await target.evaluate((el) => el === document.activeElement || el.contains(document.activeElement))) return;
    await page.keyboard.press(key);
  }
  throw new Error(`Tab did not reach the element within ${max} presses`);
}

/**
 * Navigate inside the running application (history API), as a click on a link does. A second full page
 * load would go through the mock service worker as a navigation, which msw reports as an unhandled request.
 */
export async function goInApp(page: Page, path: string): Promise<void> {
  await page.evaluate((to) => {
    window.history.pushState({}, "", to);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, path);
}
