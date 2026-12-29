import { expect, axeViolations, expectHeading, goInApp, test, type Theme } from "./fixtures";

const ADMIN_PAGES: [string, string][] = [
  ["/", "Overview"],
  ["/groups", "Groups"],
  ["/people", "People"],
  ["/labels", "Labels"],
  ["/documents", "Documents"],
  ["/datasets", "Datasets"],
  ["/authority", "Authority and policies"],
  ["/processing", "Processing"],
  ["/pipeline", "Pipeline"],
  ["/keys", "Hub keys"],
  ["/audit", "Audit"],
  ["/usage", "Usage"],
];

test("admin-overview", async ({ page }) => {
  await page.goto("/");
  await expectHeading(page, "Overview");
  await expect(page.getByRole("table", { name: "Health checks" })).toBeVisible();
  await expect(page.getByText("Config digest:")).toBeVisible();
  await expect(page.getByText("Failed, dead")).toBeVisible();
});

test("admin-groups", async ({ page }) => {
  await page.goto("/groups");
  await expectHeading(page, "Groups");
  await expect(page.getByRole("region", { name: /^Group / }).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Add a group" })).toBeVisible();
});

test("journey 5: administrator recovers processing", async ({ page }) => {
  await page.goto("/processing");
  await expectHeading(page, "Processing");
  await page.getByRole("combobox", { name: "State" }).click();
  await page.getByRole("option", { name: "failed" }).click();
  const row = page.getByRole("row").filter({ hasText: "failed" }).first();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Diagnostics" }).click();
  await expect(page.getByRole("dialog", { name: "Diagnostics" })).toBeVisible();
  await page.keyboard.press("Escape");

  const form = page.getByRole("form", { name: /Reprocess failed/ });
  await form.getByRole("button", { name: "Preview" }).click();
  await expect(form.getByText("Preview succeeded")).toBeVisible();
  await form.getByRole("button", { name: "Reprocess failed" }).click();
  await expect(form.getByText(/Applied/)).toBeVisible();
});

test("journey 6: administrator adds a person to a group", async ({ page }) => {
  await page.goto("/people");
  await expectHeading(page, "People");
  const form = page.getByRole("form", { name: /Add member/ });
  await form.getByLabel("Group").fill("sales");
  await form.getByLabel("Login").fill("anna");
  await expect(form.getByRole("button", { name: "Add member" })).toBeDisabled();
  await form.getByRole("button", { name: "Preview" }).click();
  // The diff of kh.yaml.
  await expect(form.getByText("Preview succeeded")).toBeVisible();
  await expect(form.getByText("+member.add")).toBeVisible();
  await form.getByRole("button", { name: "Add member" }).click();
  await expect(form.getByText(/Applied \(exit code 0\)/)).toBeVisible();
  await expect(form.getByText("kh serve restarts within about 20 seconds.")).toBeVisible();
});

test("journey 7: administrator creates a dataset and accepts the dialog", async ({ page }) => {
  await page.goto("/datasets");
  await expectHeading(page, "Datasets");
  const form = page.getByRole("form", { name: /Create dataset/ });
  await form.getByLabel("Dataset name").fill("suppliers");
  await form.getByLabel("Title").fill("Suppliers");
  await form.locator(".mantine-MultiSelect-input").click();
  await page.getByRole("option", { name: "sales" }).click();
  await page.keyboard.press("Escape");
  // The form states its rules and flags a name that breaks them before anything is sent.
  await form.getByLabel("Dataset name").fill("my__set");
  await expect(form.getByLabel("Dataset name")).toHaveAttribute("aria-invalid", "true");
  await expect(form.getByRole("button", { name: "Create dataset" })).toBeDisabled();
  await form.getByLabel("Dataset name").fill("suppliers");
  // No preview exists for a dataset: the dialog is the confirmation.
  await expect(form.getByRole("button", { name: "Preview" })).toHaveCount(0);
  page.once("dialog", (d) => void d.accept());
  const submit = form.getByRole("button", { name: "Create dataset" });
  await expect(submit).toBeEnabled();
  await submit.click();
  await expect(form.getByText(/Applied \(exit code 0\)/)).toBeVisible();
});

for (const theme of ["light", "dark"] as Theme[]) {
  test.describe(`axe on every admin page, ${theme} theme`, () => {
    test.use({ theme });
    test("all pages", async ({ page }) => {
      await page.goto("/");
      const found: string[] = [];
      for (const [path, heading] of ADMIN_PAGES) {
        await goInApp(page, path);
        await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
        await page.waitForLoadState("networkidle");
        for (const v of await axeViolations(page)) found.push(`${heading}: ${v}`);
      }
      expect(found).toEqual([]);
    });
  });
}

test.describe("admin screens", () => {
  test("@screenshot admin Overview and Processing", async ({ page, viewport }) => {
    test.skip(viewport?.width !== 1280, "desktop size only");
    await page.goto("/");
    await expect(page.getByRole("table", { name: "Health checks" })).toBeVisible();
    await page.screenshot({ path: "test-results/screens/admin-overview.png", fullPage: true });
    await goInApp(page, "/processing");
    await expectHeading(page, "Processing");
    await page.waitForLoadState("networkidle");
    await page.screenshot({ path: "test-results/screens/admin-processing.png", fullPage: true });
  });
});
