import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

const ADMIN = { user_id: "u1", tenant_id: "t1", role: "admin", memberships: [] };
const ANALYST = { ...ADMIN, role: "analyst" };
const PAGILA = {
  id: "c1",
  name: "Pagila",
  dialect: "postgres",
  status: "ready",
  writes_enabled: false,
  write_policy: "second_person",
  privileges: null,
  server_version: "17.5",
  created_at: "2026-12-22T10:00:00Z",
  active_version: "v1",
  warnings: [],
  latest_job: null,
};
const FILM = {
  ref: "public.film",
  kind: "table",
  description: "One row per film in the catalogue.",
  description_source: "llm",
  grain: null,
  terms: [],
  comment: null,
  row_estimate: 1000,
  primary_key: ["film_id"],
  columns: [
    { name: "film_id", data_type: "integer", nullable: false, comment: null, pii: "none", distinct_values: null },
    { name: "rating", data_type: "mpaa_rating", nullable: true, comment: null, pii: "none", distinct_values: null },
  ],
};
const INVENTORY_TO_FILM = {
  id: "r1",
  source: "public.inventory",
  source_columns: ["film_id"],
  target: "public.film",
  target_columns: ["film_id"],
  kind: "inferred",
  confidence: 0.92,
  confirmed: null,
};
const SCHEMA = { version: "v1", tables: [FILM], relationships: [INVENTORY_TO_FILM] };
const TERM = {
  term: "family friendly",
  synonyms: ["for kids"],
  definition: "Rated G or PG.",
  sql_hint: "film.rating in ('G', 'PG')",
  last_confirmed_at: null,
};

function base(me = ADMIN) {
  return {
    "GET /v1/me": { status: 200, body: me },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "GET /v1/connections/c1/schema": { status: 200, body: SCHEMA },
  };
}

async function bodyOf(requests: Request[], method: string, path: string): Promise<unknown> {
  const request = requests.find((item) => item.method === method && item.url.endsWith(path));
  return request?.json();
}

test("an admin rewrites a table's description", async () => {
  const requests = stubApi({
    ...base(),
    "PATCH /v1/connections/c1/tables/public.film": { status: 200, body: FILM },
  });
  renderAt("/c/c1/schema");

  await userEvent.click(await screen.findByText("public.film"));
  await userEvent.click(screen.getByRole("button", { name: "Edit description of public.film" }));
  const field = screen.getByLabelText("Description of public.film");
  await userEvent.clear(field);
  await userEvent.type(field, "Films we rent out.");
  await userEvent.click(screen.getByRole("button", { name: "Save description" }));

  await waitFor(async () => {
    expect(await bodyOf(requests, "PATCH", "/tables/public.film")).toEqual({
      description: "Films we rent out.",
    });
  });
});

test("an admin confirms an inferred relationship", async () => {
  const requests = stubApi({
    ...base(),
    "PATCH /v1/connections/c1/relationships/r1": {
      status: 200,
      body: { ...INVENTORY_TO_FILM, confirmed: true },
    },
  });
  renderAt("/c/c1/schema");

  const row = await screen.findByRole("row", {
    name: "public.inventory(film_id) to public.film(film_id)",
  });
  expect(within(row).getByText("inferred, 92% sure")).toBeInTheDocument();
  await userEvent.click(within(row).getByRole("button", { name: "Confirm" }));

  await waitFor(async () => {
    expect(await bodyOf(requests, "PATCH", "/relationships/r1")).toEqual({ confirmed: true });
  });
});

test("an analyst sees the schema but can't change it", async () => {
  stubApi(base(ANALYST));
  renderAt("/c/c1/schema");

  expect(await screen.findByText("public.film")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Edit description/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
  expect(screen.getByText("not decided")).toBeInTheDocument();
});

test("an admin adds a glossary term, with synonyms split at commas", async () => {
  const requests = stubApi({
    ...base(),
    "GET /v1/connections/c1/glossary": [
      { status: 200, body: [] },
      { status: 200, body: [TERM] },
    ],
    "POST /v1/connections/c1/glossary": { status: 201, body: TERM },
    "GET /v1/connections/c1/verified-queries": { status: 200, body: [] },
  });
  renderAt("/c/c1/glossary");

  const form = await screen.findByRole("form", { name: "New term" });
  await userEvent.type(within(form).getByLabelText("Term"), "family friendly");
  await userEvent.type(within(form).getByLabelText(/Synonyms/), "for kids, ");
  await userEvent.type(within(form).getByLabelText("Definition"), "Rated G or PG.");
  await userEvent.type(within(form).getByLabelText("SQL hint"), "film.rating in ('G', 'PG')");
  await userEvent.click(within(form).getByRole("button", { name: "Add term" }));

  expect(await screen.findByRole("listitem", { name: "family friendly" })).toBeInTheDocument();
  expect(await bodyOf(requests, "POST", "/glossary")).toEqual({
    term: "family friendly",
    synonyms: ["for kids"],
    definition: "Rated G or PG.",
    sql_hint: "film.rating in ('G', 'PG')",
  });
});

test("an admin searches the terms and edits one in place", async () => {
  const other = { ...TERM, term: "revenue", synonyms: [], definition: "Payments received.", sql_hint: null };
  const requests = stubApi({
    ...base(),
    "GET /v1/connections/c1/glossary": { status: 200, body: [TERM, other] },
    "PATCH /v1/connections/c1/glossary/revenue": { status: 200, body: other },
    "GET /v1/connections/c1/verified-queries": { status: 200, body: [] },
  });
  renderAt("/c/c1/glossary");

  await userEvent.type(await screen.findByLabelText("Search terms"), "payments");
  expect(screen.queryByRole("listitem", { name: "family friendly" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Edit revenue" }));
  const form = screen.getByRole("form", { name: "Edit revenue" });
  await userEvent.type(within(form).getByLabelText("Definition"), " Refunds excluded.");
  await userEvent.click(within(form).getByRole("button", { name: "Save term" }));

  expect(await screen.findByText("Term saved")).toBeInTheDocument();
  expect(await bodyOf(requests, "PATCH", "/glossary/revenue")).toEqual({
    term: "revenue",
    synonyms: [],
    definition: "Payments received. Refunds excluded.",
    sql_hint: null,
  });
});

test("an analyst reads the glossary without the forms or verified queries", async () => {
  const requests = stubApi({
    ...base(ANALYST),
    "GET /v1/connections/c1/glossary": { status: 200, body: [TERM] },
  });
  renderAt("/c/c1/glossary");

  expect(await screen.findByText("Rated G or PG.")).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "New term" })).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Verified queries" })).not.toBeInTheDocument();
  expect(requests.some((request) => request.url.endsWith("/verified-queries"))).toBe(false);
});
