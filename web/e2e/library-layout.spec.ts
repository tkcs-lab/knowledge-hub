import type { Page } from "@playwright/test";
import { axeViolations, expect, expectHeading, goInApp, openNavigation, PDF_DOC, test } from "./fixtures";

// The width of the Library: badges show their whole text, and the facets are in the navigation, not in a panel.

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("kh-mock-zone", "local"));
});

const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("every badge of the table shows its whole text and the page does not scroll sideways", async ({ page, viewport }) => {
  await page.goto("/library");
  const table = page.getByRole("table", { name: "Documents" });
  await expect(table.getByText("Confidential – local only").first()).toBeVisible();
  await expect(table.getByText("Extraction passed").first()).toBeVisible();
  const cut = await table.locator(".mantine-Badge-root").evaluateAll((badges) =>
    badges
      .filter((b) => {
        const label = b.querySelector(".mantine-Badge-label") as HTMLElement;
        return label.scrollWidth > label.clientWidth || label.getBoundingClientRect().right > b.getBoundingClientRect().right;
      })
      .map((b) => b.textContent),
  );
  expect(cut).toEqual([]);
  expect(await sideways(page)).toBeLessThanOrEqual(0);
  if (viewport?.width === 390) {
    const frame = page.getByRole("region", { name: "Documents" });
    expect(await frame.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeGreaterThan(0);
  }
});

test("the datasets and revision tables do not widen the page", async ({ page }) => {
  await page.goto("/datasets");
  await expect(page.getByRole("region", { name: "Datasets" })).toBeVisible();
  expect(await sideways(page)).toBeLessThanOrEqual(0);
  await goInApp(page, `/doc/${PDF_DOC}`);
  await page.getByRole("tab", { name: "History" }).click();
  await expect(page.getByRole("region", { name: "Revisions" })).toBeVisible();
  expect(await sideways(page)).toBeLessThanOrEqual(0);
});

test("sources and groups open in the left navigation and the table starts beside it", async ({ page, viewport }) => {
  await page.goto("/library");
  await expectHeading(page, "Library");
  const titles = page.getByRole("table", { name: "Documents" }).getByRole("button", { name: /^Document / });
  await expect(titles.first()).toBeVisible();
  const listed = await titles.allTextContents();
  await openNavigation(page);
  const main = page.getByRole("navigation", { name: "Main" });
  await main.getByRole("button", { name: "Sources" }).click();
  await main.getByRole("button", { name: "Groups" }).click();
  await expect(main.getByRole("link", { name: /^drive \(\d+\)$/ })).toBeVisible();
  await expect(page).toHaveURL(/\/library$/);
  expect(await titles.allTextContents()).toEqual(listed);
  expect(await axeViolations(page)).toEqual([]);
  if (viewport?.width === 1280) {
    const [nav, heading] = [await main.boundingBox(), await page.getByRole("heading", { level: 1 }).boundingBox()];
    expect((heading?.x ?? 0) - ((nav?.x ?? 0) + (nav?.width ?? 0))).toBeLessThan(60);
  }
  await main.getByRole("link", { name: /^sales \(\d+\)$/ }).click();
  await expectHeading(page, "sales");
  await openNavigation(page);
  await expect(main.getByRole("button", { name: "Groups" })).toHaveAttribute("aria-expanded", "true");
  await expect(main.getByRole("link", { name: /^sales \(\d+\)$/ })).toHaveAttribute("aria-current", "page");
});
