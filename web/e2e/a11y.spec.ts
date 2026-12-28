import {
  expect,
  axeViolations,
  goInApp,
  MARKDOWN_DOC,
  PDF_DOC,
  REVIEW_PLAIN,
  test,
  type Theme,
} from "./fixtures";

/** Every reader page of the journeys of 3.3, light and dark. */
for (const theme of ["light", "dark"] as Theme[]) {
  test.describe(`axe, ${theme} theme`, () => {
    test.use({ theme, person: "approver" });

    test("reader pages", async ({ page }) => {
      const pages: [string, string][] = [
        ["/", "Home"],
        ["/library?doc=00000000-0000-4000-8000-000000000017", "Library"],
        ["/library/topic:/hr", "Library, topic hr"],
        [`/doc/${MARKDOWN_DOC}`, "Document, text"],
        ["/search?q=travel", "Search"],
        ["/reviews", "Reviews"],
        [`/reviews/${REVIEW_PLAIN}`, "Review"],
        // Last: leaving the PDF page throws (page bug, see the report).
        [`/doc/${PDF_DOC}#page=2`, "Document, PDF"],
      ];
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      // Every page is checked; the failures of all pages are reported together.
      const found: string[] = [];
      for (const [path, name] of pages) {
        await goInApp(page, path);
        await expect(page.getByRole("heading", { level: 1 }).first(), name).toBeVisible();
        await page.waitForLoadState("networkidle");
        if (name === "Document, PDF") await expect(page.getByLabel("Original, page 2")).toBeVisible();
        // The drawer of the selected document fades in; axe would measure its text half transparent.
        if (name === "Library") await expect(page.getByRole("dialog")).toHaveCSS("opacity", "1");
        // The navigation opens the heading of the value on the page; axe would measure its links half unfolded.
        // On a phone the navigation is off screen until it is opened.
        if (name === "Library, topic hr" && !(await page.getByRole("button", { name: "Navigation" }).isVisible())) {
          await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: /^hr \(/ })).toBeInViewport({ ratio: 1 });
        }
        if (name === "Search") await expect(page.getByRole("article").first()).toBeVisible();
        if (name === "Review") await expect(page.getByRole("table", { name: "Metadata changes" })).toBeVisible();
        for (const v of await axeViolations(page)) found.push(`${name}: ${v}`);
        if (name.startsWith("Document,")) {
          await page.getByRole("tab", { name: "Stored text" }).click();
          const source = page.getByRole("region", { name: "Stored text" });
          await expect(source, name).toBeVisible();
          for (const v of await axeViolations(page)) found.push(`${name}, stored text: ${v}`);
          await page.getByRole("switch", { name: "Show formatted" }).click();
          await expect(source, name).toHaveCount(0);
          for (const v of await axeViolations(page)) found.push(`${name}, formatted text: ${v}`);
        }
      }
      expect(found).toEqual([]);
    });
  });
}
