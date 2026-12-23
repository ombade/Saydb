import { expect, test } from "@playwright/test";

import { connectPagila, signInAsNewAdmin } from "./session";

test("the dashboard is served with a content security policy it keeps to", async ({ page }) => {
  test.setTimeout(180_000);
  const refused: string[] = [];
  page.on("console", (message) => {
    if (message.text().includes("Content Security Policy")) {
      refused.push(message.text());
    }
  });

  const response = await page.goto("/login");
  const headers = response?.headers() ?? {};
  expect(headers["content-security-policy"]).toContain("script-src 'self'");
  expect(headers["content-security-policy"]).toContain("frame-ancestors 'none'");
  expect(headers.server).toBe("nginx");

  await signInAsNewAdmin(page, "e2e-csp");
  const connection = await connectPagila(page);
  for (const path of [connection, `${connection}/glossary`, "/approvals", "/settings/members", "/usage"]) {
    await page.goto(path);
    await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  }
  expect(refused).toEqual([]);

  const api = await page.request.get("/api/v1/me");
  expect(api.headers()["cache-control"]).toBe("no-store");
  expect(api.headers()["x-content-type-options"]).toBe("nosniff");
});
