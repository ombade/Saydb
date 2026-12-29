import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

const column = (name: string, pii = "none") => ({
  name, data_type: "text", nullable: true, comment: null, pii, distinct_values: null,
});
const table = (ref: string, rows: number, columns: ReturnType<typeof column>[]) => ({
  ref, kind: "table", description: null, description_source: "llm", grain: null, terms: [], comment: null,
  row_estimate: rows, primary_key: [], columns,
});
const REPLIES = {
  "GET /v1/me": { status: 200, body: { user_id: "u1", tenant_id: "t1", role: "analyst", memberships: [] } },
  "GET /v1/connections/c1": {
    status: 200,
    body: { id: "c1", name: "Pagila", dialect: "postgres", status: "ready", active_version: "v1", latest_job: null, privileges: null, warnings: [] },
  },
  "GET /v1/connections/c1/schema": {
    status: 200,
    body: {
      version: "v1",
      tables: [
        table("public.film", 1000, [column("title")]),
        table("public.customer", 599, [column("store"), column("email", "email")]),
      ],
      relationships: [
        { id: "r1", source: "public.customer", source_columns: ["store"], target: "public.film", target_columns: ["title"], kind: "inferred", confidence: 0.8, confirmed: null },
      ],
    },
  },
};

test("a table is found by a column's name and shows its links and personal data", async () => {
  stubApi(REPLIES);
  renderAt("/c/c1/schema");

  await userEvent.type(await screen.findByLabelText("Find a table or column"), "email");
  const list = screen.getByRole("list", { name: "Tables" });
  expect(within(list).queryByRole("button", { name: /public\.film/ })).not.toBeInTheDocument();
  await userEvent.click(within(list).getByRole("button", { name: /public\.customer/ }));

  const panel = screen.getByRole("article", { name: "Table customer" });
  expect(within(panel).getByText("personal data: email")).toBeInTheDocument();
  await userEvent.click(within(panel).getByRole("button", { name: "to film" }));
  expect(screen.getByRole("article", { name: "Table film" })).toBeInTheDocument();
});

test("the diagram opens a table by keyboard and keeps it in the address", async () => {
  stubApi(REPLIES);
  const router = renderAt("/c/c1/schema?view=diagram");

  const box = await screen.findByRole("button", { name: /^public\.customer, table/ });
  box.focus();
  await userEvent.keyboard("{Enter}");
  expect(screen.getByRole("article", { name: "Table customer" })).toBeInTheDocument();
  expect(router.state.location.search).toBe("?view=diagram&table=public.customer");
});
