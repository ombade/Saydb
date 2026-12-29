import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Table2 } from "lucide-react";
import { afterEach, expect, test } from "vitest";

import { type CommandGroup, matching } from "@/shell/commands";
import { renderAt, stubApi } from "@/test/render";

const PAGILA = {
  id: "c1",
  name: "Pagila",
  dialect: "postgres",
  status: "ready",
  active_version: 1,
  latest_job: null,
};
const table = (name: string) => ({
  ref: `public.${name}`,
  kind: "table",
  description: null,
  description_source: null,
  row_estimate: 1_000,
  primary_key: [],
  columns: [],
});

function stub() {
  return stubApi({
    "GET /v1/me": { status: 200, body: { user_id: "u1", tenant_id: "t1", role: "admin", memberships: [] } },
    "GET /v1/connections": { status: 200, body: [PAGILA] },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "GET /v1/connections/c1/schema": {
      status: 200,
      body: { version: 1, tables: [table("film"), table("film_category"), table("staff")], relationships: [] },
    },
    "GET /v1/connections/c1/conversations": { status: 200, body: { conversations: [], next_cursor: null } },
    "GET /v1/dashboards": { status: 200, body: [] },
    "GET /v1/writes": { status: 200, body: [] },
    "POST /v1/connections/c1/ask": { status: 200, text: "" },
  });
}

const box = () => screen.findByRole("combobox", { name: /^Search pages/ });

afterEach(() => {
  localStorage.clear();
});

test("Ctrl+K opens it, the arrows choose and Enter goes there", async () => {
  stub();
  const router = renderAt("/approvals");
  await screen.findByRole("button", { name: "Search and commands" });

  await userEvent.keyboard("{Control>}k{/Control}");
  await userEvent.type(await box(), "us");
  expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Usage");
  await userEvent.keyboard("{ArrowDown}{ArrowUp}{Enter}");

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/usage");
  });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(document.getElementById("content")).toHaveFocus();
});

test("on a connection it finds tables, the closest name first", async () => {
  stub();
  const router = renderAt("/c/c1/glossary");
  await userEvent.click(await screen.findByRole("button", { name: "Search and commands" }));
  await userEvent.type(await box(), "film");

  const tables = await screen.findByRole("group", { name: "Tables" });
  expect(within(tables).getAllByRole("option").map((option) => option.textContent)).toEqual([
    "filmpublic",
    "film_categorypublic",
  ]);
  await userEvent.click(within(tables).getByRole("option", { name: /^film public|^filmpublic/ }));

  await waitFor(() => {
    expect(router.state.location.pathname + router.state.location.search).toBe("/c/c1/schema?table=public.film");
  });
});

test("what matches nothing can be asked as a question, once", async () => {
  const requests = stub();
  const router = renderAt("/c/c1");
  await screen.findByRole("heading", { name: "What would you like to know?" });
  await userEvent.keyboard("{Control>}k{/Control}");
  await userEvent.type(await box(), "How many films do we have?{Enter}");

  const asked = () => requests.filter((request) => request.url.endsWith("/ask"));
  await waitFor(() => {
    expect(asked()).toHaveLength(1);
  });
  expect(await asked()[0]?.json()).toMatchObject({ question: "How many films do we have?" });
  await waitFor(() => {
    expect(router.state.location.state).toBeNull();
  });
  expect(asked()).toHaveLength(1);
});

test("Escape closes it and gives the focus back", async () => {
  stub();
  renderAt("/approvals");
  const opener = await screen.findByRole("button", { name: "Search and commands" });
  await userEvent.click(opener);
  await box();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
});

test("an address that leads nowhere says so", async () => {
  stub();
  renderAt("/nothing/here");
  expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
});

test("every typed word has to match, in the name or the hint", () => {
  const command = (label: string, hint: string) => ({
    id: label,
    label,
    hint,
    Icon: Table2,
    moves: true,
    run: () => undefined,
  });
  const groups: CommandGroup[] = [
    { name: "Tables", atFirst: 0, commands: [command("customer", "sales"), command("customer", "public")] },
  ];
  expect(matching(groups, "")).toEqual([]);
  expect(matching(groups, "  Public cust ")[0]?.commands.map(({ hint }) => hint)).toEqual(["public"]);
  expect(matching(groups, "customer film")).toEqual([]);
});
