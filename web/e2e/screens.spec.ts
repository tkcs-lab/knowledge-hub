import { goInApp, MARKDOWN_DOC, PDF_DOC, REVIEW_DEGRADED, expect, test } from "./fixtures";

// One full-page screenshot per reader page, for the owner's gate: web/test-results/screens/<name>.png.
// `npx playwright test --grep @screenshot` runs only these.

const shot = (name: string) => `test-results/screens/${name}.png`;

test.describe("reader screens", () => {
  test.use({ person: "approver" });

  test("@screenshot reader pages", async ({ page, viewport }) => {
    test.skip(viewport?.width !== 1280, "desktop size only");
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("link", { name: /^Document 07/ }).first()).toBeVisible();
    await page.screenshot({ path: shot("home"), fullPage: true });

    await goInApp(page, "/library?sort=title_asc");
    await expect(page.getByRole("button", { name: "Document 01 Pricing", exact: true })).toBeVisible();
    await page.screenshot({ path: shot("library"), fullPage: true });

    await goInApp(page, `/doc/${PDF_DOC}`);
    await expect(page.getByLabel("Original, page 1")).toBeVisible();
    await page.screenshot({ path: shot("document-pdf"), fullPage: true });

    await goInApp(page, `/reviews/${REVIEW_DEGRADED}`);
    await expect(page.getByRole("table", { name: "Metadata changes" })).toBeVisible();
    await page.screenshot({ path: shot("review"), fullPage: true });

    await goInApp(page, "/search?q=travel");
    await expect(page.getByRole("article").first()).toBeVisible();
    await page.screenshot({ path: shot("search"), fullPage: true });
    void MARKDOWN_DOC;
  });
});
