import { expect, test } from "@playwright/test";

import { pagilaReadDsn, signInAsNewAdmin } from "./session";

test("an admin connects Pagila, sees the privilege report and reads the schema", async ({
  page,
}) => {
  await signInAsNewAdmin(page);
  await page.getByRole("link", { name: "Connect a database" }).click();
  await page.getByLabel("Name").fill("Pagila");
  await page.getByLabel("Read connection string").fill(pagilaReadDsn());
  await page.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByText("dbsay_read can only read")).toBeVisible();

  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/c\/[0-9a-f-]+\/schema$/);
  await page.getByLabel("Schemas").fill("public");
  // No model is configured for these tests, and none should be called.
  await page.getByLabel("Describe tables with the model").uncheck();
  await page.getByRole("button", { name: "Read schema" }).click();
  await expect(page.getByText(/No model calls/)).toBeVisible();
  await page.getByRole("button", { name: "Start" }).click();

  const progress = page.getByRole("progressbar", { name: "Reading the schema" });
  await expect(progress).toBeVisible();
  await expect(progress).toHaveAttribute("aria-valuenow", "100", { timeout: 120_000 });
  await expect(page.getByText(/^Read\. Refresh after/)).toBeVisible();
  await page.screenshot({ path: "test-results/connect-pagila.png", fullPage: true });
});
