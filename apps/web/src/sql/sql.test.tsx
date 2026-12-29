import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter } from "react-router";
import { expect, test } from "vitest";

import { sortRows, toCsv } from "@/ask/table";
import { renderAt, stubApi } from "@/test/render";

const PAGILA = {
  id: "c1",
  name: "Pagila",
  dialect: "postgres",
  status: "ready",
  active_version: 1,
  latest_job: null,
};
const FILM = {
  ref: "public.film",
  kind: "table",
  description: null,
  description_source: null,
  row_estimate: 1_000,
  primary_key: ["film_id"],
  columns: [{ name: "film_id", data_type: "integer", nullable: false, pii: "none", comment: null }],
};

function stub(sql: Parameters<typeof stubApi>[0][string]) {
  return stubApi({
    "GET /v1/me": {
      status: 200,
      body: { user_id: "u1", tenant_id: "t1", role: "analyst", memberships: [] },
    },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "GET /v1/connections/c1/schema": { status: 200, body: { version: 1, tables: [FILM], relationships: [] } },
    "POST /v1/connections/c1/sql": sql,
    "GET /v1/dashboards": { status: 200, body: [] },
    "POST /v1/dashboards": { status: 201, body: { id: "d1", title: "Stock", charts: [] } },
    "POST /v1/connections/c1/sql/saved": { status: 201, body: { id: "q1", name: "Films" } },
  });
}

async function openWith(sql: string): Promise<ReturnType<typeof createMemoryRouter>> {
  const router = renderAt("/approvals");
  await router.navigate("/c/c1/sql", { state: { sql } });
  return router;
}

test("a query brought from an answer runs and shows its rows", async () => {
  const requests = stub({
    status: 200,
    body: { columns: ["films"], rows: [[1000]], truncated: false, sql: "", elapsed_ms: 4, warnings: [] },
  });
  await openWith("select count(*) as films from film");

  await userEvent.click(await screen.findByRole("button", { name: "Run" }));

  expect(await screen.findByRole("cell", { name: "1000" })).toBeInTheDocument();
  const ran = requests.find((request) => request.url.endsWith("/sql"));
  expect(await ran?.json()).toEqual({ sql: "select count(*) as films from film" });
});

test("a result goes on a new dashboard with the SQL that was run", async () => {
  const ran = { columns: ["films"], rows: [[1000]], truncated: false, sql: "", elapsed_ms: 4, warnings: [] };
  const requests = stub({ status: 200, body: ran });
  await openWith("select count(*) as films from film");
  await userEvent.click(await screen.findByRole("button", { name: "Run" }));

  await userEvent.click(await screen.findByRole("button", { name: "Add to dashboard" }));
  await userEvent.type(await screen.findByLabelText("Name of the new dashboard"), "Stock");
  await userEvent.type(screen.getByLabelText("Title of the chart"), "Films");
  await userEvent.click(screen.getByRole("button", { name: "Add" }));

  const made = () => requests.find((sent) => sent.method === "POST" && sent.url.endsWith("/v1/dashboards"));
  await waitFor(() => {
    expect(made()).toBeDefined();
  });
  expect(await made()?.json()).toMatchObject({
    connection_id: "c1",
    title: "Stock",
    charts: [{ title: "Films", kind: "number", sql: "select count(*) as films from film", y: ["films"] }],
  });
});

test("a refused statement shows the guard's reason and what to do", async () => {
  stub({
    status: 422,
    body: {
      error: {
        code: "guard_rejected",
        message: "only select statements are allowed",
        details: { rule: "read_only", hint: "Propose changes on Ask." },
        trace_id: null,
      },
    },
  });
  await openWith("delete from film");

  await userEvent.click(await screen.findByRole("button", { name: "Run" }));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("only select statements are allowed");
  expect(alert).toHaveTextContent("Propose changes on Ask.");
});

test("clicking a table puts its name in the editor, and the query can be saved", async () => {
  const requests = stub({ status: 200 });
  await openWith("select * from ");

  await userEvent.click(await screen.findByRole("button", { name: "public.film" }));
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await userEvent.type(screen.getByLabelText("Name of the query"), "Films{Enter}");

  expect(await screen.findByText("Saved", { selector: "p" })).toBeInTheDocument();
  const saved = requests.find((request) => request.url.endsWith("/sql/saved") && request.method === "POST");
  const body = (await saved?.json()) as { name: string; sql: string };
  expect(body.name).toBe("Films");
  expect(body.sql).toContain("public.film");
});

test("rows sort by number even when decimals arrive as text, nulls last", () => {
  const rows = [["9.5"], [null], ["10.25"]];

  expect(sortRows(rows, { column: 0, descending: false })).toEqual([["9.5"], ["10.25"], [null]]);
  expect(sortRows(rows, { column: 0, descending: true })).toEqual([["10.25"], ["9.5"], [null]]);
});

test("a CSV can't smuggle a formula into a spreadsheet, and numbers stay numbers", () => {
  const csv = toCsv(["name", "change"], [['=HYPERLINK("http://x")', "-4.50"], ["a,b", null]]);

  expect(csv).toBe('name,change\r\n"\'=HYPERLINK(""http://x"")",-4.50\r\n"a,b",');
});
