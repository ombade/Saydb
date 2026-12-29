import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { changedAgo } from "@/dashboards/builder/changed";
import { dashboard, me, PAGILA, summary } from "@/dashboards/builder/fixtures";
import type { DashboardSummary } from "@/dashboards/types";
import { renderAt, stubApi } from "@/test/render";

const OWN = summary();
const THEIRS = summary({ id: "d2", title: "Stock levels", owner_name: "Grace", mine: false, can_edit: false, shared: true });

function show(dashboards: DashboardSummary[], replies: Parameters<typeof stubApi>[0] = {}) {
  const requests = stubApi({
    "GET /v1/me": me("analyst"),
    "GET /v1/connections": { status: 200, body: [PAGILA] },
    "GET /v1/dashboards": { status: 200, body: dashboards },
    ...replies,
  });
  return { requests, router: renderAt("/dashboards") };
}

async function openMenu(title: string) {
  await userEvent.click(await screen.findByRole("button", { name: `Options for ${title}` }));
  return (await screen.findAllByRole("menuitem")).map((item) => item.textContent);
}

test("own dashboards come first, then the shared ones with their maker", async () => {
  show([THEIRS, OWN]);

  const own = await screen.findByRole("region", { name: "Your dashboards" });
  const shared = await screen.findByRole("region", { name: "Shared with the workspace" });
  expect(within(own).getByRole("link", { name: "Sales overview" })).toHaveAttribute("href", "/dashboards/d1");
  expect(within(own).getByText("6 charts")).toBeInTheDocument();
  expect(within(shared).getByText("Pagila, by Grace")).toBeInTheDocument();
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  expect(screen.queryByLabelText("Search dashboards")).not.toBeInTheDocument();
});

test("the menu has only what the person may do", async () => {
  show([OWN, THEIRS]);

  expect(await openMenu("Sales overview")).toEqual(["Open", "Copy", "Share", "Delete"]);
  await userEvent.keyboard("{Escape}");
  expect(await openMenu("Stock levels")).toEqual(["Open", "Copy"]);
});

test("an admin may delete a shared one but not stop sharing it", async () => {
  show([{ ...THEIRS, can_edit: true }]);

  expect(await openMenu("Stock levels")).toEqual(["Open", "Copy", "Delete"]);
});

test("sharing is sent and said", async () => {
  const { requests } = show([OWN], {
    "PUT /v1/dashboards/d1/sharing": { status: 200, body: dashboard({ shared: true }) },
  });

  await openMenu("Sales overview");
  await userEvent.click(screen.getByRole("menuitem", { name: "Share" }));

  expect(await screen.findByText("Shared with the workspace")).toBeInTheDocument();
  const sent = requests.find(({ url }) => url.endsWith("/sharing"));
  expect(await sent?.json()).toEqual({ shared: true });
});

test("deleting asks first, and the focus isn't lost with the card", async () => {
  const { requests } = show([OWN], {
    "GET /v1/dashboards": [
      { status: 200, body: [OWN] },
      { status: 200, body: [] },
    ],
    "DELETE /v1/dashboards/d1": { status: 204 },
  });
  const deletes = () => requests.filter(({ method }) => method === "DELETE").length;

  await openMenu("Sales overview");
  await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
  await userEvent.click(await screen.findByRole("button", { name: "Keep" }));
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Options for Sales overview" })).toHaveFocus();
  });
  expect(deletes()).toBe(0);

  await openMenu("Sales overview");
  await userEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
  await userEvent.click(await screen.findByRole("button", { name: "Delete" }));

  expect(await screen.findByText("No dashboards yet.")).toBeInTheDocument();
  await waitFor(() => {
    expect(screen.getByRole("heading", { name: "Your dashboards" })).toHaveFocus();
  });
  expect(deletes()).toBe(1);
});

test("more than eight can be searched", async () => {
  show(Array.from({ length: 9 }, (_, index) => summary({ id: `d${index}`, title: `Report ${index}` })));

  await userEvent.type(await screen.findByLabelText("Search dashboards"), "report 7");
  expect(screen.getByRole("link", { name: "Report 7" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Report 1" })).not.toBeInTheDocument();

  await userEvent.type(screen.getByLabelText("Search dashboards"), "x");
  expect(screen.getByText("No dashboard matches.")).toBeInTheDocument();
});

test("an example fills the box, and an empty dashboard can be made", async () => {
  const { requests, router } = show([], {
    "POST /v1/dashboards": { status: 201, body: dashboard() },
    "GET /v1/dashboards/d1": { status: 200, body: dashboard() },
  });

  await userEvent.click(await screen.findByRole("button", { name: /dashboard for the CEO/ }));
  expect(screen.getByLabelText("What the dashboard should show")).toHaveValue(
    "Build a dashboard for the CEO with an overview of sales",
  );
  await userEvent.click(screen.getByRole("button", { name: "Start with an empty one" }));

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/dashboards/d1");
  });
  const sent = requests.find(({ method }) => method === "POST");
  expect(await sent?.json()).toMatchObject({ connection_id: "c1", charts: [] });
});

test("without a readable database it says what to do", async () => {
  show([], { "GET /v1/connections": { status: 200, body: [{ ...PAGILA, active_version: null }] } });

  expect(await screen.findByRole("link", { name: "Open its Schema tab" })).toHaveAttribute("href", "/c/c1/schema");
  expect(screen.queryByLabelText("What the dashboard should show")).not.toBeInTheDocument();
});

test("when it changed, in words", () => {
  const now = Date.parse("2026-12-29T12:00:00Z");

  expect(changedAgo("2026-12-29T11:59:50Z", now)).toBe("just now");
  expect(changedAgo("2026-12-29T10:00:00Z", now)).toBe("2 hours ago");
  expect(changedAgo("2026-12-28T10:00:00Z", now)).toBe("yesterday");
});
