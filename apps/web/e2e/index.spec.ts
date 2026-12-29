import { expect, test } from "@playwright/test";

import { signInAsNewAdmin } from "./session";

test("a visitor gets the index page and a signed-in person their connections", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Ask your database/);
  await expect(page.getByRole("article", { name: "Revenue by month" }).getByRole("figure")).toBeVisible();
  await page.getByRole("link", { name: "Use the SDK" }).click();
  await expect(page.getByRole("heading", { name: /Python SDK/ })).toBeInViewport();
  await page.getByRole("button", { name: "Shell" }).click();
  await expect(page.getByText("dbsay ingest")).toBeVisible();

  await signInAsNewAdmin(page, "e2e-index");
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Connections" })).toBeVisible();
});
