import {
  expect,
  expectHeading,
  FINANCE_DOC,
  goInApp,
  MARKDOWN_DOC,
  PDF_DOC,
  SUPERSEDED_DOC,
  test,
} from "./fixtures";

test.describe("journey 1: employee finds a policy", () => {
  test("Library, Topics, hr, sort, open, read, download", async ({ page }) => {
    await page.goto("/");
    // The "Library" entry of the navigation list only toggles its children and does not navigate
    // (page bug, see the report): go there inside the application.
    await goInApp(page, "/library");
    await expectHeading(page, "Library");

    const facets = page.getByRole("navigation", { name: "Library facets" });
    await facets.getByRole("treeitem").filter({ hasText: "Topics" }).click();
    await facets.getByRole("button", { name: /^hr \(/ }).click();
    await expectHeading(page, "topic:hr");

    await page.getByRole("button", { name: /^Sort:/ }).click();
    await page.getByRole("menuitem", { name: "Updated, oldest first" }).click();
    await expect(page).toHaveURL(/sort=updated_asc/);

    await page.getByLabel("Title").fill("Document 17");
    // The title filter is debounced: wait until it is in the URL, or the list reloads under the click.
    await expect(page).toHaveURL(/q=Document/);
    await expect(page.getByRole("button", { name: /^Document \d+ / })).toHaveCount(1);
    await page.getByRole("button", { name: "Document 17 Pricing", exact: true }).click();
    await page.getByRole("link", { name: "Open", exact: true }).click();
    await expectHeading(page, "Document 17 Pricing");
    await expect(page.getByLabel("Original, page 1")).toBeVisible();

    const download = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download original" }).click();
    // The mock service worker does not answer a download navigation, so only the request is checked.
    expect((await download).url()).toContain(`/api/v1/documents/${PDF_DOC}/original`);

    // The extracted text of a text document.
    await goInApp(page, `/doc/${MARKDOWN_DOC}`);
    await expect(page.getByText("Travel is booked through the portal.")).toBeVisible();
  });
});

test.describe("journey 2: employee checks authority", () => {
  test("Search, filter authoritative, superseded document links to the newer one", async ({ page }) => {
    await page.goto("/search");
    await page.getByLabel("Search the knowledge").fill("travel");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(page.getByRole("article").first()).toBeVisible();

    await page.getByRole("combobox", { name: "Authority" }).click({ force: true });
    await page.getByRole("option", { name: "authoritative" }).click();
    await page.keyboard.press("Escape");
    await expect(page).toHaveURL(/authority=authoritative/);
    const articles = page.getByRole("article");
    await expect(articles.first()).toBeVisible();
    for (const text of await articles.allInnerTexts()) expect(text).toContain("authoritative");

    await goInApp(page, `/doc/${SUPERSEDED_DOC}`);
    await expect(page.getByText(/Superseded by/)).toBeVisible();
    await page.getByRole("link", { name: "Document 17 Pricing" }).click();
    await expectHeading(page, "Document 17 Pricing");
  });
});

test.describe("journey 3: employee opens a link from Claude", () => {
  test("a link with #page=2 lands on page 2 of the PDF", async ({ page }) => {
    await page.goto(`/doc/${PDF_DOC}#page=2`);
    await expectHeading(page, "Document 17 Pricing");
    await expect(page.getByLabel("Original, page 2")).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Page" })).toHaveValue("2");
  });

  test.describe("Link opened by a non-member", () => {
    test.use({ expectedConsole: [/404/] });
    test("shows the neutral message", async ({ page }) => {
      await page.goto(`/doc/${FINANCE_DOC}`);
      await expect(page.getByText("This document does not exist or you cannot open it.")).toBeVisible();
    });
  });
});

test.describe("journey 4: approver reviews", () => {
  test.use({ person: "approver" });
  test("Home, review with degraded extraction, accept with authority and note", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("link", { name: "2 reviews waiting" }).click();
    await expectHeading(page, "Reviews");
    await page.getByRole("link", { name: "Partner price list (scanned)" }).click();
    await expectHeading(page, "Partner price list (scanned)");

    // The diff is text: the script is shown, not run.
    await expect(page.getByText("<script>alert(1)</script>", { exact: false })).toBeVisible();
    await expect(page.getByRole("table", { name: "Metadata changes" })).toBeVisible();
    await expect(page.getByText("Extraction degraded")).toBeVisible();
    await expect(page.getByText("table lost")).toBeVisible();

    await page.getByRole("radio", { name: /Accept the degraded extraction/ }).check();
    await page.getByLabel("Authority").selectOption("guideline");
    await page.getByLabel("Note").fill("Scan is readable enough.");
    await page.getByRole("button", { name: "Save decision" }).click();
    await expect(page.getByText("Decision saved")).toBeVisible();
    await expect(page).toHaveURL(/\/reviews$/);
  });
});
