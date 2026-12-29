import { expect, type Locator, test } from "@playwright/test";

import { connectPagila, signInAsNewAdmin } from "./session";

// Five Pagila eval questions. The stack answers them from e2e/replay.json, which holds their
// gold SQL, so this proves the path from the browser to the database and back, not the model.
const QUESTIONS: { question: string; check: (turn: Locator) => Promise<void> }[] = [
  {
    question: "How many films do we have?",
    check: async (turn) => {
      await expect(turn.getByRole("cell", { name: "1000", exact: true })).toBeVisible();
    },
  },
  {
    question: "Number of films per rating please",
    check: async (turn) => {
      await expect(turn.getByText("5 rows")).toBeVisible();
      await expect(turn.getByRole("cell", { name: "NC-17", exact: true })).toBeVisible();
    },
  },
  {
    question: "How many films are in each category?",
    check: async (turn) => {
      await expect(turn.getByText("16 rows")).toBeVisible();
      await expect(turn.getByRole("cell", { name: "Sports", exact: true })).toBeVisible();
    },
  },
  {
    question:
      "Who are our top 5 customers by total amount paid? I need first name, last name and the total.",
    check: async (turn) => {
      await expect(turn.getByText("5 rows")).toBeVisible();
      await expect(turn.getByRole("columnheader", { name: "total" })).toBeVisible();
    },
  },
  {
    question: "Show total payments per month with the change from the month before.",
    check: async (turn) => {
      await expect(turn.getByRole("columnheader", { name: "month" })).toBeVisible();
    },
  },
];

test("five eval questions are answered through the dashboard", async ({ page }) => {
  test.setTimeout(240_000);
  await signInAsNewAdmin(page);
  const connection = await connectPagila(page);
  await page.goto(connection);

  for (const { question, check } of QUESTIONS) {
    await page.getByLabel("Question").fill(question);
    await page.getByRole("button", { name: "Ask" }).click();
    const turn = page.getByRole("article", { name: question });
    await expect(turn.getByRole("link", { name: "Show trace" })).toBeVisible({ timeout: 60_000 });
    await expect(turn.getByRole("alert")).toHaveCount(0);
    await check(turn);
  }

  const first = page.getByRole("article", { name: QUESTIONS[0]?.question });
  await first.getByRole("button", { name: "Yes" }).click();
  await expect(first.getByRole("button", { name: "Yes" })).toHaveAttribute("aria-pressed", "true");
  await page.screenshot({ path: "test-results/ask-five.png", fullPage: true });

  await first.getByRole("link", { name: "Show trace" }).click();
  await expect(page.getByRole("heading", { name: "Trace" })).toBeVisible();
  await expect(page.getByText("Marked right", { exact: true })).toBeVisible();
  await expect(page.getByRole("list", { name: "Stages" }).getByText("Write the query")).toBeVisible();
});
