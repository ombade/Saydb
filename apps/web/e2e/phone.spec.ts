import { expect, test } from "@playwright/test";

import { buildSalesDashboard, connectPagila, signInAsNewAdmin } from "./session";

test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, contextOptions: { reducedMotion: "reduce" } });

/** How far the page scrolls sideways. As a string: these files are type-checked for Node. */
const OVERFLOW = "document.documentElement.scrollWidth - document.documentElement.clientWidth";
/** Movement that never ends, which has to stop under reduced motion. */
const ENDLESS = `document.getAnimations().filter((animation) =>
  animation.playState === "running" && animation.effect.getComputedTiming().iterations === Infinity).length`;

test("no page scrolls sideways on a phone, or keeps moving under reduced motion", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  const found: Record<string, unknown> = {};
  const check = async (name: string) => {
    const sideways = await page.evaluate(OVERFLOW);
    const endless = await page.evaluate(ENDLESS);
    if (sideways !== 0 || endless !== 0) {
      found[name] = { sideways, endless };
    }
    if (process.env.E2E_SHOTS) {
      await page.screenshot({ path: `${process.env.E2E_SHOTS}/${name.replace(/\W+/g, "-")}.png` });
    }
  };
  await check("index");
  await page.goto("/login");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await check("login");

  await signInAsNewAdmin(page, "e2e-phone");
  const connection = await connectPagila(page);
  await buildSalesDashboard(page);
  const dashboard = new URL(page.url()).pathname;
  const pages: [string, string, string][] = [
    ["connections", "/", "Connections"],
    ["connect", "/connections/new", "Connect a database"],
    ["ask", connection, "What would you like to know?"],
    ["sql", `${connection}/sql`, "Pagila"],
    ["schema", `${connection}/schema`, "Tables (22)"],
    ["diagram", `${connection}/schema?view=diagram`, "Tables (22)"],
    ["glossary", `${connection}/glossary`, "Terms"],
    ["dashboards", "/dashboards", "Your dashboards"],
    ["dashboard", dashboard, "Sales overview"],
    ["approvals", "/approvals", "Approvals"],
    ["members", "/settings/members", "Members"],
    ["usage", "/usage", "Usage"],
    ["audit", "/audit", "Audit log"],
    ["not found", "/nowhere", "Page not found"],
  ];
  for (const [name, path, heading] of pages) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: heading, exact: true }).first()).toBeAttached();
    await page.waitForLoadState("networkidle");
    await check(name);
  }

  await page.getByRole("button", { name: "Search and commands" }).click();
  await page.getByRole("combobox", { name: /^Search pages/ }).fill("audit");
  await check("command menu");
  await page.getByRole("option", { name: "Audit", exact: true }).click();
  await expect(page).toHaveURL(/\/audit$/);
  expect(found).toEqual({});
});
