import { expect, test } from "@playwright/test";

import { connectPagila, signInAsNewAdmin } from "./session";

const QUESTION = "What is in the film table?";

test("a question about a table is answered without a query, then moves on to its data", async ({ page }) => {
  test.setTimeout(180_000);
  await signInAsNewAdmin(page, "e2e-structure");
  await page.goto(await connectPagila(page));
  await page.getByLabel("Question").fill(QUESTION);
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  const turn = page.getByRole("article", { name: QUESTION });
  await expect(turn.getByText("The film table lists the films")).toBeVisible({ timeout: 60_000 });
  await expect(turn.getByRole("button", { name: /^public.film,/ })).toBeVisible();
  await expect(turn.getByRole("table")).toHaveCount(0);

  await page.reload();
  await expect(turn.getByRole("button", { name: /^public.language,/ })).toBeVisible();

  await turn.getByRole("button", { name: "How many films do we have?" }).click();
  const next = page.getByRole("article", { name: "How many films do we have?" });
  await expect(next.getByRole("cell", { name: "1000", exact: true })).toBeVisible({ timeout: 60_000 });
});
