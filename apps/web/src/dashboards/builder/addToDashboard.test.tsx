import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { expect, test } from "vitest";

import { AddToDashboard } from "@/dashboards/AddToDashboard";
import { chart, dashboard, summary } from "@/dashboards/builder/fixtures";
import { type Dashboard, MAX_CHARTS } from "@/dashboards/types";
import { Providers } from "@/components/Providers";
import { stubApi } from "@/test/render";

const kept = { ...chart("Total revenue", "number"), id: "kept", width: 3, height: 1 };
const conflict = {
  status: 409,
  body: { error: { code: "conflict", message: "someone saved it first", details: {}, trace_id: null } },
};

function Page() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        onClick={() => {
          setOpen(true);
        }}
      >
        Add it
      </button>
      <AddToDashboard
        connectionId="c1"
        title="Films per category"
        sql="select name, films from counts"
        columns={["name", "films"]}
        rows={[["Action", 64]]}
        open={open}
        onOpenChange={setOpen}
      />
    </>
  );
}

async function open(replies: Parameters<typeof stubApi>[0]) {
  const requests = stubApi(replies);
  const router = createMemoryRouter([{ element: <Providers />, children: [{ index: true, element: <Page /> }] }]);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: "Add it" }));
  await screen.findByLabelText("Title of the chart");
  return requests;
}

const saves = (requests: Request[], method: string) =>
  Promise.all(
    requests
      .filter((request) => request.method === method)
      .map((request) => request.clone().json() as Promise<Dashboard>),
  );

test("a chart goes to the end of an existing dashboard, again after a conflict", async () => {
  const requests = await open({
    "GET /v1/dashboards": {
      status: 200,
      body: [
        summary({ id: "elsewhere", title: "Other database", connection_id: "c2" }),
        summary({ id: "theirs", title: "Not mine", mine: false, can_edit: false }),
        summary(),
      ],
    },
    "GET /v1/dashboards/d1": [
      { status: 200, body: dashboard({ version: 4 }) },
      { status: 200, body: dashboard({ version: 5, charts: [kept] }) },
    ],
    "PUT /v1/dashboards/d1": [conflict, { status: 200, body: dashboard({ version: 6 }) }],
  });

  expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
    "Sales overview",
    "New dashboard",
  ]);
  expect(screen.getByLabelText("Title of the chart")).toHaveValue("Films per category");
  expect(screen.getByText(/^As an? /)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Add" }));

  expect(await screen.findByRole("link", { name: "Open" })).toHaveAttribute("href", "/dashboards/d1");
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Add it" })).toHaveFocus();
  });
  const [first, second] = await saves(requests, "PUT");
  expect(first?.version).toBe(4);
  expect(second).toMatchObject({
    version: 5,
    title: "Sales overview",
    range: { preset: "last_30_days" },
    charts: [{ id: "kept" }, { title: "Films per category", sql: "select name, films from counts" }],
  });
  expect(second?.charts[1]?.id).not.toBe("kept");
});

test("a second conflict is shown, and nothing typed is lost", async () => {
  const requests = await open({
    "GET /v1/dashboards": { status: 200, body: [summary()] },
    "GET /v1/dashboards/d1": { status: 200, body: dashboard() },
    "PUT /v1/dashboards/d1": conflict,
  });

  await userEvent.click(screen.getByRole("button", { name: "Add" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("someone saved it first");
  expect(screen.getByLabelText("Title of the chart")).toHaveValue("Films per category");
  expect(await saves(requests, "PUT")).toHaveLength(2);
});

test("a full dashboard can't be picked, and a new one takes a name", async () => {
  const requests = await open({
    "GET /v1/dashboards": { status: 200, body: [summary({ chart_count: MAX_CHARTS })] },
    "POST /v1/dashboards": { status: 201, body: dashboard({ id: "made", title: "Films" }) },
  });

  expect(screen.getByRole("option", { name: "Sales overview, full" })).toBeDisabled();
  expect(screen.getByText("A dashboard holds at most 24 charts.")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Name of the new dashboard"), "Films");
  await userEvent.click(screen.getByRole("button", { name: "Add" }));

  expect(await screen.findByRole("link", { name: "Open" })).toHaveAttribute("href", "/dashboards/made");
  const [made] = await saves(requests, "POST");
  expect(made).toMatchObject({ connection_id: "c1", title: "Films", charts: [{ title: "Films per category" }] });
});
