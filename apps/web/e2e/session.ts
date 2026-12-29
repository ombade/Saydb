import { expect, type Page } from "@playwright/test";

/** Sign in through the test form as a new person, who gets a new workspace as its admin. */
export async function signInAsNewAdmin(page: Page, prefix = "e2e-admin"): Promise<string> {
  const login = `${prefix}-${Date.now().toString()}`;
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

export function pagilaWriteDsn(): string {
  const dsn = process.env.E2E_PAGILA_WRITE_DSN;
  if (!dsn) {
    throw new Error("set E2E_PAGILA_WRITE_DSN; `make e2e` does");
  }
  return dsn;
}

/** Connect the compose Pagila and read its schemas (`public` unless given) without model calls.
 * Leaves the page on the connection's Schema tab and returns the connection's path, like
 * `/c/<id>`. */
export async function connectPagila(page: Page, schemas = "public"): Promise<string> {
  const dsn = pagilaReadDsn();
  await page.getByRole("link", { name: "Connect a database" }).click();
  await page.getByLabel("Name").fill("Pagila");
  await page.getByLabel("Read connection string").fill(dsn);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/c\/[0-9a-f-]+\/schema$/);
  await readSchema(page, schemas);
  return new URL(page.url()).pathname.replace(/\/schema$/, "");
}

export async function readSchema(page: Page, schemas = "public"): Promise<void> {
  await page.getByLabel("Schemas").fill(schemas);
  await page.getByLabel("Describe tables with the model").uncheck();
  await page.getByRole("button", { name: /^(Read schema|Refresh)$/ }).click();
  await page.getByRole("button", { name: "Start" }).click();
  const progress = page.getByRole("progressbar", { name: "Reading the schema" });
  await expect(progress).toHaveAttribute("aria-valuenow", "100", { timeout: 120_000 });
}

const SALES_REQUEST = "Build a dashboard for the CEO with an overview of sales";

/** Build the recorded sales dashboard: goes through the form with its suggestions and the plan as it is. Ends on the dashboard. */
export async function buildSalesDashboard(page: Page): Promise<void> {
  await page.goto("/dashboards");
  await page.getByRole("button", { name: SALES_REQUEST }).click();
  await page.getByRole("button", { name: "Plan it" }).click();
  await expect(page.getByRole("heading", { name: "A few quick questions" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "Payments received" })).toBeChecked();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Here's my plan" })).toBeVisible();
  await page.getByRole("button", { name: "Build 6 charts" }).click();
  await expect(page).toHaveURL(/\/dashboards\/[0-9a-f-]+$/);
  await expect(page.getByRole("heading", { name: "Sales overview" })).toBeVisible();
}
