import { expect, test } from "@playwright/test";

import { pagilaReadDsn, pagilaWriteDsn, readSchema, signInAsNewAdmin } from "./session";

// Sets activebool to true, which it already is, so the sandbox looks the same after every run.
const CHANGE = "Mark customer 1 in the sandbox as active";

test("a change is proposed, approved by a second person, run and audited", async ({ browser }) => {
  test.setTimeout(240_000);
  const ana = await (await browser.newContext()).newPage();
  await signInAsNewAdmin(ana, "e2e-ana");
  await ana.getByRole("link", { name: "Connect a database" }).click();
  await ana.getByLabel("Name").fill("Pagila");
  await ana.getByLabel("Read connection string").fill(pagilaReadDsn());
  await ana.getByLabel("Write connection string (optional)").fill(pagilaWriteDsn());
  await expect(ana.getByLabel("Who approves a change")).toHaveValue("second_person");
  await ana.getByRole("button", { name: "Save" }).click();
  await expect(ana).toHaveURL(/\/c\/[0-9a-f-]+\/schema$/);
  await readSchema(ana, "public, sandbox");
  const connection = new URL(ana.url()).pathname.replace(/\/schema$/, "");

  await ana.getByRole("link", { name: "Members" }).click();
  await ana.getByRole("button", { name: "Create invite link" }).click();
  const link = await ana.getByLabel("Invite link for an analyst").inputValue();

  const ben = await (await browser.newContext()).newPage();
  const benLogin = await signInAsNewAdmin(ben, "e2e-ben");
  await ben.goto(link);
  await ben.getByRole("button", { name: "Join workspace" }).click();
  await expect(ben.getByRole("heading", { name: "Connections" })).toBeVisible();
  await expect(ben.getByText("analyst", { exact: true })).toBeVisible();

  // An analyst sees a change only when they may see its tables.
  await ana.reload();
  const benTables = ana.getByRole("group", { name: benLogin });
  await benTables.getByLabel("sandbox.customer", { exact: true }).check();
  await benTables.getByRole("button", { name: `Save tables for ${benLogin}` }).click();
  await expect(benTables.getByText("Saved.")).toBeVisible();

  await ana.goto(connection);
  await ana.getByLabel("Question").fill(CHANGE);
  await ana.getByRole("button", { name: "Ask" }).click();
  const turn = ana.getByRole("article", { name: CHANGE });
  await expect(turn.getByText(/This would change 1 rows/)).toBeVisible({ timeout: 60_000 });

  await ana.getByRole("link", { name: "Open approvals" }).click();
  const waiting = ana.getByRole("article", { name: /^Change / });
  await expect(waiting.getByText("You asked for this; someone else approves it.")).toBeVisible();
  await expect(waiting.getByRole("button", { name: "Approve" })).toHaveCount(0);

  await ben.getByRole("link", { name: "Approvals" }).click();
  const toApprove = ben.getByRole("article", { name: /^Change / });
  await expect(toApprove.getByText("update sandbox.customer set activebool = true")).toBeVisible();
  await toApprove.getByRole("button", { name: "Approve" }).click();
  await expect(ben.getByText("Nothing here.")).toBeVisible();

  await ana.reload();
  await ana.getByRole("button", { name: "Approved", exact: true }).click();
  await ana.getByRole("button", { name: "Run the change" }).click();
  await ana.getByRole("button", { name: "All", exact: true }).click();
  await expect(ana.getByText("Changed 1 rows.")).toBeVisible();

  await ana.getByRole("link", { name: "Audit" }).click();
  const approved = ana.getByRole("row").filter({
    has: ana.getByRole("cell", { name: "Change approved", exact: true }),
  });
  await expect(approved.getByRole("cell", { name: benLogin, exact: true })).toBeVisible();
  await expect(ana.getByRole("cell", { name: "Change made", exact: true })).toBeVisible();
  await ana.screenshot({ path: "test-results/audit.png", fullPage: true });
});
