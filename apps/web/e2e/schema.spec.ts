import { expect, test } from "@playwright/test";

import { connectPagila, signInAsNewAdmin } from "./session";

test("someone finds a table in the list, then follows its links in the diagram", async ({ page }) => {
  test.setTimeout(120_000);
  await signInAsNewAdmin(page, "e2e-schema");
  const connection = await connectPagila(page);
  await page.goto(`${connection}/schema`);
  await page.getByLabel("Find a table or column").fill("rental_rate");
  await page.getByRole("list", { name: "Tables" }).getByRole("button", { name: "public.film", exact: true }).click();
  await expect(page.getByRole("article", { name: "Table film" })).toBeVisible();

  await page.getByRole("button", { name: "Diagram" }).click();
  const drawing = page.getByRole("group", { name: /^Diagram of the tables/ });
  await expect(drawing.getByRole("button")).toHaveCount(22);
  await drawing.getByRole("button", { name: /^public\.payment,/ }).click();
  await expect(page.getByRole("article", { name: "Table payment" })).toBeVisible();
  await page.getByLabel("Only payment and its links").check();
  await expect(drawing.getByRole("button", { name: /^public\.rental,/ })).toBeVisible();
  await expect(drawing.getByRole("button", { name: /^public\.language,/ })).toHaveCount(0);
  const saved = page.waitForEvent("download");
  await page.getByRole("button", { name: "Save as image" }).click();
  expect((await saved).suggestedFilename()).toBe("Pagila tables.png");

  await page.getByRole("link", { name: "Open in the editor" }).click();
  await expect(page.getByLabel("SQL", { exact: true })).toContainText("from public.payment");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("100 rows", { exact: true })).toBeVisible();
});
