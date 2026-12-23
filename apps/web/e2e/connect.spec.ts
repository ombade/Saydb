import { expect, test } from "@playwright/test";

import { pagilaReadDsn, readSchema, signInAsNewAdmin } from "./session";

test("an admin connects Pagila, sees the privilege report and reads the schema", async ({
  page,
}) => {
  // The first schema read on a fresh stack downloads the embedding model (about 100 MB).
  test.setTimeout(180_000);
  await signInAsNewAdmin(page);
  await page.getByRole("link", { name: "Connect a database" }).click();
  await page.getByLabel("Name").fill("Pagila");
  await page.getByLabel("Read connection string").fill(pagilaReadDsn());
  await page.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByText("dbsay_read can only read")).toBeVisible();

  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/c\/[0-9a-f-]+\/schema$/);
  await readSchema(page);
  await expect(page.getByText(/^Read\. Refresh after/)).toBeVisible();
  await page.screenshot({ path: "test-results/connect-pagila.png", fullPage: true });
});
