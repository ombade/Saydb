import { expect, test } from "@playwright/test";

import { connectPagila, signInAsNewAdmin } from "./session";

const QUESTION = "How many films do we have?";

test("a thread survives a reload, and its SQL runs again and opens in the editor", async ({ page }) => {
  test.setTimeout(180_000);
  await signInAsNewAdmin(page, "e2e-threads");
  const connection = await connectPagila(page);
  await page.goto(connection);
  await page.getByLabel("Question").fill(QUESTION);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const turn = page.getByRole("article", { name: QUESTION });
  await expect(turn.getByRole("cell", { name: "1000", exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(page).toHaveURL(/\?thread=/);

  await page.reload();
  await expect(turn.getByRole("cell")).toHaveCount(0);
  await turn.getByRole("button", { name: "Run again" }).click();
  await expect(turn.getByRole("cell", { name: "1000", exact: true })).toBeVisible();

  await turn.getByRole("link", { name: "Open in the SQL editor" }).click();
  await expect(page).toHaveURL(/\/sql$/);
  await expect(page.getByLabel("SQL", { exact: true })).toContainText(/count/i);
});

test("someone writes, runs and saves a query, and a write is refused", async ({ page }) => {
  test.setTimeout(180_000);
  await signInAsNewAdmin(page, "e2e-sql");
  const connection = await connectPagila(page);
  await page.goto(`${connection}/sql`);
  const editor = page.getByLabel("SQL", { exact: true });

  await editor.click();
  await page.keyboard.type("select title, length from film order by film_id limit 3");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText("3 rows", { exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "ACADEMY DINOSAUR" })).toBeVisible();

  await page.getByRole("button", { name: "Add to dashboard" }).click();
  await page.getByLabel("Name of the new dashboard").fill("Film lengths");
  await page.getByLabel("Title of the chart").fill("Three lengths");
  await page.getByRole("dialog").getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByLabel("Name of the query").fill("Three films");
  await page.getByRole("button", { name: "Save query" }).click();
  await page.getByRole("button", { name: "Saved", exact: true }).click();
  await expect(page.getByRole("button", { name: "Three films", exact: true })).toBeVisible();

  await editor.click();
  await page.keyboard.press("Control+a");
  await page.keyboard.type("delete from film");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Control+Enter");
  await expect(page.getByRole("alert")).toBeVisible();
});
