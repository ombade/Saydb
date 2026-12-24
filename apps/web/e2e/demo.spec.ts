import { expect, test } from "@playwright/test";

// Against `make e2e-demo-up`: the api in demo mode, answers from e2e/replay.json.
test("a demo visitor gets the sample read and an answer to a suggested question", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/login");
  await expect(page.getByRole("complementary", { name: "Demo" })).toContainText("Public demo");

  await page.getByLabel("Test sign-in (local only)").fill(`e2e-demo-${Date.now().toString()}`);
  await page.getByRole("button", { name: /^Sign in as/ }).click();

  // No connect form: the sample is connected for the new workspace and its Ask tab opens.
  await expect(page).toHaveURL(/\/c\/[0-9a-f-]+$/, { timeout: 30_000 });
  await expect(page.getByRole("heading", { name: "Pagila (sample)" })).toBeVisible();
  const suggestion = page.getByRole("button", { name: "How many films are in each category?" });
  await expect(suggestion).toBeVisible({ timeout: 120_000 });

  await suggestion.click();
  await expect(page.getByText("16 rows")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("cell", { name: "Sports", exact: true })).toBeVisible();

  await page.goto("/");
  await expect(page.getByRole("link", { name: "Pagila (sample)" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Connect a database" })).toHaveCount(0);
  const refused = await page.request.post("/api/v1/connections", {
    headers: { "x-requested-with": "dbsay" },
    data: { name: "mine", read_dsn: "postgresql://someone:pw@db.example.com:5432/shop" },
  });
  expect(refused.status()).toBe(403);
});
