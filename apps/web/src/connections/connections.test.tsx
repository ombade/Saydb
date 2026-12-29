import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { schemaList } from "@/connections/IngestionPanel";
import { dialectOf } from "@/pages/NewConnectionPage";
import { renderAt, stubApi } from "@/test/render";

const ADMIN = { user_id: "u1", tenant_id: "t1", role: "admin", memberships: [] };
const ANALYST = { ...ADMIN, role: "analyst" };
const SAFE = { user: "dbsay_read", safe: true, reasons: [], fix_script: null };
const UNSAFE = {
  user: "dbsay_write",
  safe: false,
  reasons: ["can INSERT into public.payment"],
  fix_script: "CREATE ROLE dbsay_read LOGIN;\nGRANT SELECT ON ALL TABLES IN SCHEMA public TO dbsay_read;",
};
const PAGILA = {
  id: "c1",
  name: "Pagila",
  dialect: "postgres",
  status: "ready",
  writes_enabled: false,
  write_policy: "second_person",
  privileges: SAFE,
  server_version: "17.5",
  created_at: "2026-12-22T10:00:00Z",
  active_version: null,
  warnings: [],
  latest_job: null,
};
const JOB = {
  id: "j1",
  connection_id: "c1",
  kind: "ingest",
  state: "running",
  progress: 0.4,
  done: 8,
  total: 20,
  failed: 0,
  message: "reading tables",
  error: null,
  created_at: "2026-12-22T10:00:00Z",
  updated_at: "2026-12-22T10:00:01Z",
};

test("only an admin is offered to connect a database", async () => {
  stubApi({ "GET /v1/me": { status: 200, body: ANALYST }, "GET /v1/connections": { status: 200, body: [PAGILA] } });

  renderAt("/");

  expect(await screen.findByRole("link", { name: "Pagila" })).toHaveAttribute("href", "/c/c1");
  expect(screen.queryByRole("link", { name: "Connect a database" })).toBeNull();
});

test("testing a connection shows what the read credential can do, with the fix", async () => {
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "POST /v1/connections/check": {
      status: 200,
      body: { dialect: "postgres", server_version: "17.5", database: "pagila", privileges: UNSAFE, warnings: ["x"], refused: false },
    },
  });
  renderAt("/connections/new");

  await userEvent.type(await screen.findByLabelText("Name"), "Pagila");
  await userEvent.type(screen.getByLabelText("Read connection string"), "postgresql://dbsay_write:pw@pagila:5432/pagila");
  expect(screen.getByText(/^PostgreSQL\./)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Test connection" }));

  expect(await screen.findByText("can INSERT into public.payment")).toBeInTheDocument();
  expect(screen.getByText(/CREATE ROLE dbsay_read LOGIN/)).toBeInTheDocument();
  const sent = requests.find((request) => request.url.endsWith("/v1/connections/check"));
  expect(sent?.headers.get("x-requested-with")).toBe("dbsay");
  expect(await sent?.json()).toMatchObject({ name: "Pagila", write_dsn: null });
});

test("a credential the workspace refuses can't be saved", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "POST /v1/connections/check": {
      status: 200,
      body: { dialect: "postgres", server_version: "17.5", database: "pagila", privileges: UNSAFE, warnings: ["x"], refused: true },
    },
  });
  renderAt("/connections/new");

  await userEvent.type(await screen.findByLabelText("Name"), "Pagila");
  await userEvent.type(screen.getByLabelText("Read connection string"), "postgresql://u:p@h/d");
  await userEvent.click(screen.getByRole("button", { name: "Test connection" }));

  expect(await screen.findByText(/refuses such a credential/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
});

test("saving opens the new connection's schema page", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "POST /v1/connections": { status: 201, body: PAGILA },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
  });
  const router = renderAt("/connections/new");

  await userEvent.type(await screen.findByLabelText("Name"), "Pagila");
  await userEvent.type(screen.getByLabelText("Read connection string"), "postgresql://u:p@h/d");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/c/c1/schema");
  });
  expect(await screen.findByText(/Not read yet/)).toBeInTheDocument();
  expect(screen.getByText(/can only read/)).toHaveTextContent("dbsay_read can only read");
});

test("reading the schema shows the estimate, then the job's progress to the end", async () => {
  const estimate = { tables: 20, unchanged: 0, to_describe: 20, llm_calls: 20, llm_calls_allowed: 30, tokens: 41000 };
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "POST /v1/connections/c1/ingest": { status: 200, body: { estimate, describes: true, job: JOB } },
    "GET /v1/jobs/j1": [
      { status: 200, body: JOB },
      { status: 200, body: { ...JOB, state: "done", progress: 1, done: 20, message: "20 tables" } },
    ],
  });
  renderAt("/c/c1/schema");

  await userEvent.type(await screen.findByLabelText("Schemas"), "public");
  await userEvent.click(screen.getByRole("button", { name: "Read schema" }));
  expect(await screen.findByText(/about 20 model calls \(41,000 tokens\), at most 30/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Start" }));

  expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "40");
  expect(await screen.findByText("20 tables", {}, { timeout: 3000 })).toBeInTheDocument();
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
  const bodies = await Promise.all(
    requests.filter((request) => request.url.endsWith("/ingest")).map((request) => request.json()),
  );
  expect(bodies).toEqual([
    { schemas: ["public"], describe: true, confirm: false },
    { schemas: ["public"], describe: true, confirm: true },
  ]);
});

test("helpers read connection strings and schema lists", () => {
  expect(dialectOf("postgresql+psycopg://u:p@h/d")).toBe("PostgreSQL");
  expect(dialectOf("mysql://u:p@h/d")).toBe("MySQL");
  expect(dialectOf("mongodb://u:p@a:27017,b:27017/shop")).toBe("MongoDB");
  expect(dialectOf("mongodb+srv://u:p@cluster.example.net/shop")).toBe("MongoDB");
  expect(dialectOf("sqlite:///x")).toBeNull();
  expect(schemaList(" public, sales ,")).toEqual(["public", "sales"]);
  expect(schemaList("  ")).toBeNull();
});
