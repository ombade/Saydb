import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

import { buildSalesDashboard, connectPagila, signInAsNewAdmin } from "./session";

// WCAG 2.1 A and AA rules, which axe can check without a person.
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

const THEMES = ["dark", "light"] as const;

// Parts that arrive late fade in, and one caught halfway has too little contrast. The colours
// they end on are the same without the fade.
test.use({ contextOptions: { reducedMotion: "reduce" } });

/** Problems in both themes, since a colour can pass in one and fail in the other. */
async function violations(page: Page): Promise<string[]> {
  const found: string[] = [];
  for (const theme of THEMES) {
    // As strings: these files are type-checked for Node, which has no `document`.
    await page.evaluate(`document.documentElement.dataset.theme = "${theme}"`);
    // Colours fade when the theme changes and axe has to see the final ones. Jump to the end
    // rather than wait: one inside a closed <details> never gets there by itself.
    await page.evaluate(`document.getAnimations()
      .filter((animation) => animation.effect.getComputedTiming().iterations !== Infinity)
      .forEach((animation) => animation.finish())`);
    found.push(...(await violationsNow(page)).map((problem) => `${theme}: ${problem}`));
  }
  return found;
}

async function violationsNow(page: Page): Promise<string[]> {
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  return results.violations.map(
    (violation) =>
      `${violation.id}: ${violation.help} (${violation.nodes.map((node) => node.target.join(" ")).join(", ")})`,
  );
}

test("the sign-in page has no accessibility violations", async ({ page }) => {
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "dbsay" })).toBeVisible();
  expect(await violations(page)).toEqual([]);
});

test("the index page has no accessibility violations", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("article", { name: "Revenue by category" }).getByRole("figure")).toBeVisible();
  expect(await violations(page)).toEqual([]);
});

test("the main pages have no accessibility violations", async ({ page }) => {
  test.setTimeout(180_000);
  await signInAsNewAdmin(page, "e2e-axe");
  const connection = await connectPagila(page);
  await buildSalesDashboard(page);
  const dashboard = new URL(page.url()).pathname;
  const pages: [string, string][] = [
    ["/", "Connections"],
    ["/connections/new", "Connect a database"],
    [connection, "Pagila"],
    [`${connection}/sql`, "Pagila"],
    [`${connection}/schema`, "Tables (22)"],
    [`${connection}/schema?view=diagram&table=public.film`, "Tables (22)"],
    [`${connection}/glossary`, "Terms"],
    ["/dashboards", "Your dashboards"],
    [dashboard, "Sales overview"],
    ["/approvals", "Approvals"],
    ["/settings/members", "Members"],
    ["/usage", "Usage"],
    ["/audit", "Audit log"],
  ];
  const found: Record<string, string[]> = {};
  for (const [path, heading] of pages) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: heading, exact: true }).first()).toBeVisible();
    const problems = await violations(page);
    if (problems.length > 0) {
      found[path.replace(connection, "/c/:id")] = problems;
    }
  }
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("combobox", { name: /^Search pages/ })).toBeFocused();
  const menu = await violations(page);
  if (menu.length > 0) {
    found["command menu"] = menu;
  }
  expect(found).toEqual({});
});

test("the check finds a planted violation", async ({ page }) => {
  await page.setContent(
    '<html lang="en"><body><main><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></main></body></html>',
  );
  expect((await violations(page)).some((problem) => problem.includes("image-alt"))).toBe(true);
});
