import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

import script from "../../public/theme.js?raw";

const ADMIN = { user_id: "u1", tenant_id: "t1", role: "admin", memberships: [] };

/** What index.html does before React starts. */
function loadPage() {
  delete document.documentElement.dataset.theme;
  window.eval(script);
}

afterEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

test("a first visit is dark", () => {
  loadPage();
  expect(document.documentElement.dataset.theme).toBe("dark");
});

test("choosing light is remembered on the next load", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/connections": { status: 200, body: [] },
  });
  loadPage();
  renderAt("/");

  await userEvent.click(await screen.findByRole("button", { name: "Use the light theme" }));

  expect(document.documentElement.dataset.theme).toBe("light");
  expect(screen.getByRole("button", { name: "Use the dark theme" })).toBeInTheDocument();
  loadPage();
  expect(document.documentElement.dataset.theme).toBe("light");
});
