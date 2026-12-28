import { expect, expectHeading, goInApp, openNavigation, PDF_DOC, tabTo, test } from "./fixtures";

// Tab, Shift+Tab, Enter, Space and arrow keys; text entry types into a focused field.

test.describe("journey 1 with the keyboard", () => {
  test("Library, Topics, hr, open the document, download", async ({ page }) => {
    await page.goto("/");
    await goInApp(page, "/library");
    await expectHeading(page, "Library");

    // Focus is on the heading after the route change and the navigation is before it; on a phone focus is on the
    // button that opened the navigation, and the navigation is after that.
    await openNavigation(page);
    const phone = await page.getByRole("button", { name: "Navigation" }).isVisible();
    const main = page.getByRole("navigation", { name: "Main" });
    const topics = main.getByRole("button", { name: "Topics" });
    await tabTo(page, topics, 80, phone ? "Tab" : "Shift+Tab");
    await page.keyboard.press("Space");
    await expect(topics).toHaveAttribute("aria-expanded", "true");
    const hr = main.getByRole("link", { name: /^hr \(/ });
    await tabTo(page, hr);
    await page.keyboard.press("Enter");
    await expectHeading(page, "topic:hr");

    const title = page.getByLabel("Title");
    await tabTo(page, title);
    await page.keyboard.type("Document 17");
    // The title filter is debounced: wait until it is in the URL, or the list reloads under the focus.
    await expect(page).toHaveURL(/q=Document/);
    const row = page.getByRole("button", { name: "Document 17 Pricing", exact: true });
    await expect(row).toBeVisible();
    await tabTo(page, row);
    await page.keyboard.press("Enter");
    const open = page.getByRole("link", { name: "Open", exact: true });
    await tabTo(page, open);
    await page.keyboard.press("Enter");
    await expectHeading(page, "Document 17 Pricing");

    const download = page.waitForEvent("download");
    await tabTo(page, page.getByRole("link", { name: "Download original" }));
    await page.keyboard.press("Enter");
    // The mock service worker does not answer a download navigation, so only the request is checked.
    expect((await download).url()).toContain(`/api/v1/documents/${PDF_DOC}/original`);
  });
});

test.describe("journey 3 with the keyboard", () => {
  test("the PDF link lands on page 2 and the pager works", async ({ page }) => {
    await page.goto(`/doc/${PDF_DOC}#page=2`);
    await expectHeading(page, "Document 17 Pricing");
    await expect(page.getByLabel("Original, page 2")).toBeVisible();
    const previous = page.getByRole("button", { name: "Previous" });
    await tabTo(page, previous);
    await page.keyboard.press("Enter");
    await expect(page.getByLabel("Original, page 1")).toBeVisible();
    await tabTo(page, page.getByRole("button", { name: "Next" }));
    await page.keyboard.press("Space");
    await expect(page.getByLabel("Original, page 2")).toBeVisible();
    // The tabs are reached and changed with the arrow keys.
    await tabTo(page, page.getByRole("tab", { name: "Preview" }));
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: "Stored text" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("region", { name: "Stored text" })).toContainText("# Self-test");
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: "Details" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("list", { name: "Details" }).or(page.getByLabel("Details").first())).toBeVisible();
  });

  test.describe("a non-member", () => {
    test.use({ expectedConsole: [/404/] });
    test("sees the neutral message", async ({ page }) => {
      await page.goto("/doc/00000000-0000-4000-8000-0000000000f1");
      await expect(page.getByText("This document does not exist or you cannot open it.")).toBeVisible();
    });
  });
});

test.describe("journey 4 with the keyboard", () => {
  test.use({ person: "approver" });
  test("Home, review, decide", async ({ page }) => {
    await page.goto("/");
    const waiting = page.getByRole("link", { name: "2 reviews waiting" });
    await tabTo(page, waiting);
    await page.keyboard.press("Enter");
    await expectHeading(page, "Reviews");
    const item = page.getByRole("link", { name: "Partner price list (scanned)" });
    await tabTo(page, item);
    await page.keyboard.press("Enter");
    await expectHeading(page, "Partner price list (scanned)");
    await expect(page.getByText("Extraction degraded")).toBeVisible();

    const accept = page.getByRole("radio", { name: /Accept the degraded extraction/ });
    await tabTo(page, accept);
    await page.keyboard.press("Space");
    await expect(accept).toBeChecked();
    const authority = page.getByLabel("Authority");
    await tabTo(page, authority);
    await page.keyboard.press("ArrowDown");
    await tabTo(page, page.getByLabel("Note"));
    await page.keyboard.type("Readable enough.");
    await tabTo(page, page.getByRole("button", { name: "Save decision" }));
    await page.keyboard.press("Enter");
    await expect(page.getByText("Decision saved")).toBeVisible();
    await expect(page).toHaveURL(/\/reviews$/);
  });
});
