import { expect, type Page, test } from "@playwright/test";

import { buildSalesDashboard, connectPagila, signInAsNewAdmin } from "./session";

const card = (page: Page, name: string) => page.getByRole("article", { name, exact: true });

async function choose(page: Page, chart: string, item: string): Promise<void> {
  await card(page, chart).getByRole("button", { name: `Options for ${chart}` }).click();
  await page.getByRole("menuitem", { name: item, exact: true }).click();
}

test("someone builds a dashboard, narrows it with a click and changes it in words", async ({ page }) => {
  test.setTimeout(180_000);
  await signInAsNewAdmin(page, "e2e-dash");
  await connectPagila(page);
  await buildSalesDashboard(page);
  await expect(page.getByRole("article")).toHaveCount(6);
  const total = card(page, "Total revenue");
  await expect(total).toContainText("67,416.51");

  // The total doesn't read categories, but every payment leads to its film and category.
  await card(page, "Revenue by category").getByRole("button", { name: /^Sports/ }).click();
  await expect(total).toContainText("9,902.86");
  await page.getByRole("button", { name: "Clear Category: Sports" }).click();
  await expect(total).toContainText("67,416.51");

  await card(page, "Revenue by month").getByRole("button", { name: /^Feb 2022/ }).click();
  await expect(total).toContainText("10,164.97");
  // A film has no payment date, so this one says that it still covers every month.
  await expect(card(page, "Films by rating")).toContainText(/Not narrowed by/);
  await page.getByRole("button", { name: "See the rows" }).click();
  await expect(page.getByRole("dialog").getByRole("row").nth(1)).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /^Clear .*Feb 2022/ }).click();
  await expect(total).toContainText("67,416.51");

  await page.getByLabel("What to change").fill("add the top 5 customers");
  await page.getByRole("button", { name: "Change", exact: true }).click();
  await expect(card(page, "Top 5 customers").getByRole("row")).toHaveCount(6);
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("article")).toHaveCount(7);
});

test("the maker edits by hand, shares, copies and deletes a dashboard", async ({ page }) => {
  test.setTimeout(180_000);
  await signInAsNewAdmin(page, "e2e-dash-edit");
  await connectPagila(page);
  await buildSalesDashboard(page);

  await choose(page, "Rentals by weekday", "Duplicate");
  await expect(page.getByRole("article")).toHaveCount(7);
  await card(page, "Revenue by category").getByRole("button", { name: /^Options for/ }).click();
  await page.getByRole("menuitem", { name: "Colour" }).click();
  await page.getByRole("menuitemradio", { name: "Violet" }).click();
  await expect(card(page, "Revenue by category").locator('[fill="var(--chart-7)"]').first()).toBeVisible();
  await card(page, "Films by rating").getByRole("button", { name: "Options for Films by rating" }).click();
  await page.getByRole("menuitem", { name: "Change type" }).click();
  await page.getByRole("menuitem", { name: /^Bar/ }).first().click();
  await expect(card(page, "Films by rating").getByRole("figure")).toHaveAccessibleName(/PG-13/);
  await choose(page, "Films by rating", "Remove");
  await expect(page.getByRole("article")).toHaveCount(6);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByRole("article")).toHaveCount(7);

  await page.getByRole("button", { name: /^Dates:/ }).click();
  await page.getByLabel("From", { exact: true }).fill("1990-01-01");
  await page.getByLabel("To", { exact: true }).fill("1990-12-31");
  await page.getByRole("button", { name: "Use these dates" }).click();
  await expect(card(page, "Total revenue")).not.toContainText("67,416.51");
  await expect(card(page, "Films by rating")).toContainText("Date range doesn't apply");
  await page.getByRole("button", { name: /^Dates:/ }).click();
  await page.getByRole("button", { name: "All dates", exact: true }).click();
  await expect(card(page, "Total revenue")).toContainText("67,416.51");

  await page.getByRole("button", { name: "Share", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Share", exact: true }).click();
  await expect(page.getByRole("button", { name: "Stop sharing" })).toBeVisible();
  await expect(page.getByText("Shared", { exact: true })).toBeVisible();

  const original = page.url();
  await page.getByRole("button", { name: "More options" }).click();
  await page.getByRole("menuitem", { name: "Make a copy" }).click();
  await expect(page).not.toHaveURL(original);
  await expect(page.getByText("Private", { exact: true })).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(7);

  await page.getByRole("button", { name: "More options" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboards$/);
  await expect(page.getByRole("link", { name: "Sales overview" })).toHaveCount(1);
});
