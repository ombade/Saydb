import { expect, type Page } from "@playwright/test";

/** Sign in through the test form as a new person, who gets a new workspace as its admin. */
export async function signInAsNewAdmin(page: Page): Promise<string> {
  const login = `e2e-admin-${Date.now().toString()}`;
  await page.goto("/login");
  await page.getByLabel("Test sign-in (local only)").fill(login);
  await page.getByRole("button", { name: /^Sign in as/ }).click();
  await expect(page.getByRole("heading", { name: "Connections" })).toBeVisible();
  return login;
}

export function pagilaReadDsn(): string {
  const dsn = process.env.E2E_PAGILA_READ_DSN;
  if (!dsn) {
    throw new Error("set E2E_PAGILA_READ_DSN; `make e2e` does");
  }
  return dsn;
}
