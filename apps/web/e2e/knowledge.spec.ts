import { expect, test } from "@playwright/test";

import { connectPagila, signInAsNewAdmin } from "./session";

test("an admin edits the schema and glossary, and the next answer uses the new term", async ({
  page,
}) => {
  test.setTimeout(180_000);
  await signInAsNewAdmin(page, "e2e-knowledge");
  // sandbox.rental points at public.inventory and public.staff with no declared key, so
  // reading both schemas gives relationships that are inferred and wait for a decision.
  const connection = await connectPagila(page, "public, sandbox");

  await page.getByText("public.film", { exact: true }).click();
  await page.getByRole("button", { name: "Edit description of public.film", exact: true }).click();
  await page.getByLabel("Description of public.film", { exact: true }).fill("Every film the stores can rent out.");
  await page.getByRole("button", { name: "Save description" }).click();
  await expect(page.getByText("Every film the stores can rent out.")).toBeVisible();

  const link = page
    .getByRole("row")
    .filter({ hasText: "inferred" })
    .filter({ has: page.getByRole("button", { name: "Confirm" }) })
    .first();
  const name = await link.getAttribute("aria-label");
  await link.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByRole("row", { name: name ?? "" }).getByText("confirmed")).toBeVisible();

  await page.getByRole("link", { name: "Glossary" }).click();
  const form = page.getByRole("form", { name: "New term" });
  await form.getByLabel("Term").fill("family friendly");
  await form.getByLabel(/Synonyms/).fill("for kids");
  await form.getByLabel("Definition").fill("Films rated G or PG.");
  await form.getByLabel("SQL hint").fill("film.rating in ('G', 'PG')");
  await form.getByRole("button", { name: "Add term" }).click();
  await expect(page.getByRole("listitem", { name: "family friendly" })).toBeVisible();

  await page.goto(connection);
  const question = "How many family friendly films are there?";
  await page.getByLabel("Question").fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
  const turn = page.getByRole("article", { name: question });
  await expect(turn.getByText("Glossary terms used: family friendly")).toBeVisible({
    timeout: 60_000,
  });
  await expect(turn.getByRole("cell", { name: "372", exact: true })).toBeVisible();
});
