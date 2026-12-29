import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

const CONNECTION = { status: "ready", dialect: "postgresql", active_version: null, latest_job: null };
const PAGILA = { ...CONNECTION, id: "c1", name: "Pagila" };
const SAKILA = { ...CONNECTION, id: "c2", name: "Sakila", dialect: "mysql" };

function stub(more: Parameters<typeof stubApi>[0] = {}) {
  stubApi({
    "GET /v1/me": {
      status: 200,
      body: { user_id: "u1", tenant_id: "t1", role: "analyst", memberships: [] },
    },
    "GET /v1/connections": { status: 200, body: [PAGILA, SAKILA] },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "GET /v1/connections/c2": { status: 200, body: SAKILA },
    "GET /v1/writes": { status: 200, body: [] },
    ...more,
  });
}

afterEach(() => {
  localStorage.clear();
});

test("a connection's pages mark Connections as the current section", async () => {
  stub();
  renderAt("/c/c1");

  const nav = await screen.findByRole("navigation", { name: "Main" });

  expect(within(nav).getByRole("link", { current: "page" })).toHaveTextContent("Connections");
});

test("the switcher moves to the other connection and keeps the tab", async () => {
  stub();
  const router = renderAt("/c/c1/glossary");

  await userEvent.click(await screen.findByRole("button", { name: "Connection: Pagila. Switch" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: /Sakila/ }));

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/c/c2/glossary");
  });
});

test("the phone menu closes after picking a section", async () => {
  stub();
  const router = renderAt("/");

  await userEvent.click(await screen.findByRole("button", { name: "Open the menu" }));
  const drawer = await screen.findByRole("dialog", { name: "Menu" });
  await userEvent.click(within(drawer).getByRole("link", { name: "Approvals" }));

  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  expect(router.state.location.pathname).toBe("/approvals");
});

test("a pinned sidebar stays pinned on the next visit", async () => {
  stub();
  renderAt("/");
  const pin = await screen.findByRole("button", { name: "Keep sidebar open" });
  expect(pin).toHaveAttribute("aria-pressed", "false");

  await userEvent.click(pin);

  expect(pin).toHaveAttribute("aria-pressed", "true");
  expect(localStorage.getItem("dbsay-sidebar-pinned")).toBe("true");
});

test("an analyst sees the sections they can use, and how many changes wait", async () => {
  stub({ "GET /v1/writes": { status: 200, body: [{ id: "w1" }, { id: "w2" }] } });
  renderAt("/usage");

  const nav = await screen.findByRole("navigation", { name: "Main" });
  expect(await within(nav).findByRole("link", { name: /Approvals.*2 waiting/ })).toBeInTheDocument();
  expect(within(nav).getByRole("link", { name: "Dashboards" })).toBeInTheDocument();
  expect(within(nav).queryByRole("link", { name: "Usage" })).not.toBeInTheDocument();
});
