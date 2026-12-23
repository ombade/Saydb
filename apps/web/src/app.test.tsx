import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

const ME = {
  user_id: "u1",
  tenant_id: "t1",
  role: "admin",
  memberships: [{ tenant_id: "t1", tenant_name: "Pagila team", role: "admin" }],
};
const SIGNED_OUT = {
  status: 401,
  body: { error: { code: "unauthenticated", message: "sign in", details: {}, trace_id: null } },
};

test("someone signed out is sent to the sign-in page", async () => {
  stubApi({ "GET /v1/me": SIGNED_OUT });

  const router = renderAt("/usage");

  const link = await screen.findByRole("link", { name: "Sign in with GitHub" });
  expect(link).toHaveAttribute("href", "/api/v1/auth/github/start");
  expect(router.state.location.pathname).toBe("/login");
});

test("a signed-in member sees the navigation and their connections", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ME },
    "GET /v1/connections": {
      status: 200,
      body: [{ id: "c1", name: "Pagila", status: "ready" }],
    },
  });

  renderAt("/");

  expect(await screen.findByText("Pagila")).toBeInTheDocument();
  const nav = screen.getByRole("navigation", { name: "Main" });
  for (const section of ["Connections", "Approvals", "Members", "Usage"]) {
    expect(nav).toHaveTextContent(section);
  }
});

test("signing out sends the CSRF header and returns to the sign-in page", async () => {
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ME },
    "GET /v1/connections": { status: 200, body: [] },
    "POST /v1/auth/logout": { status: 204 },
  });
  const router = renderAt("/");

  await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/login");
  });
  const logout = requests.find((request) => request.url.endsWith("/v1/auth/logout"));
  expect(logout?.headers.get("x-requested-with")).toBe("dbsay");
  const reads = requests.filter((request) => request.method === "GET");
  expect(reads.every((request) => !request.headers.has("x-requested-with"))).toBe(true);
});

test("an API that can't be reached says so instead of showing the sign-in page", async () => {
  stubApi({
    "GET /v1/me": {
      status: 500,
      body: { error: { code: "internal_error", message: "boom", details: {}, trace_id: null } },
    },
  });

  renderAt("/");

  expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach the API: boom");
});
