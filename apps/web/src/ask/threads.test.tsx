import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

const PAGILA = {
  id: "c1",
  name: "Pagila",
  dialect: "postgres",
  status: "ready",
  active_version: 1,
  latest_job: null,
};
const THREAD = {
  id: "t1",
  connection_id: "c1",
  title: "Films per category",
  created_at: "2026-12-28T10:00:00Z",
  last_active_at: "2026-12-28T10:00:00Z",
};
const TURN = {
  id: 1,
  created_at: "2026-12-28T10:00:00Z",
  question: "Films per category",
  standalone_question: "How many films are in each category?",
  outcome: "answer",
  sql: "SELECT name, count(*) FROM category GROUP BY name",
  options: [],
  trace_id: "tr1",
};
const STREAM = `event: started\ndata: ${JSON.stringify({ trace_id: "tr2", conversation_id: "t1" })}\n\nevent: refusal\ndata: ${JSON.stringify({ question: "q", reason: "no prices", trace_id: "tr2" })}\n\n`;

function stub(extra: Parameters<typeof stubApi>[0] = {}) {
  return stubApi({
    "GET /v1/me": {
      status: 200,
      body: { user_id: "u1", tenant_id: "t1", role: "analyst", memberships: [] },
    },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "GET /v1/connections/c1/conversations": {
      status: 200,
      body: { conversations: [THREAD], next_cursor: null },
    },
    "GET /v1/conversations/t1": {
      status: 200,
      body: { ...THREAD, truncated: false, turns: [TURN] },
    },
    "POST /v1/connections/c1/ask": { status: 200, text: STREAM },
    ...extra,
  });
}

test("a thread opened from its address continues with its id", async () => {
  const requests = stub();
  renderAt("/c/c1?thread=t1");

  expect(await screen.findByRole("article", { name: "Films per category" })).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Question"), "and by month?{Enter}");
  await screen.findByRole("article", { name: "and by month?" });

  const asked = requests.find((request) => request.url.endsWith("/ask"));
  expect(await asked?.json()).toMatchObject({ question: "and by month?", conversation_id: "t1" });
  expect(screen.getByRole("article", { name: "Films per category" })).toBeInTheDocument();
});

test("the first question puts the new thread in the address and keeps the answer", async () => {
  stub();
  const router = renderAt("/c/c1");

  await userEvent.type(await screen.findByLabelText("Question"), "What do films cost?{Enter}");

  expect(await screen.findByText(/no prices/)).toBeInTheDocument();
  expect(router.state.location.search).toBe("?thread=t1");
  // Still the live conversation, not the stored copy, which has other turns.
  expect(screen.queryByRole("article", { name: "Films per category" })).not.toBeInTheDocument();
});

test("an earlier answer has no rows until it is run again", async () => {
  const requests = stub({
    "POST /v1/connections/c1/sql": {
      status: 200,
      body: { columns: ["name", "films"], rows: [["Action", 64]], truncated: false, sql: "", elapsed_ms: 3, warnings: [] },
    },
  });
  renderAt("/c/c1?thread=t1");

  await userEvent.click(await screen.findByRole("button", { name: "Run again" }));

  expect(await screen.findByRole("cell", { name: "Action" })).toBeInTheDocument();
  const ran = requests.find((request) => request.url.endsWith("/sql"));
  expect(await ran?.json()).toEqual({ sql: TURN.sql });
});

test("deleting the open thread asks first, then starts a new conversation", async () => {
  const requests = stub({ "DELETE /v1/conversations/t1": { status: 204 } });
  const router = renderAt("/c/c1?thread=t1");
  const list = await screen.findByRole("complementary", { name: "Conversations" });

  await userEvent.click(await within(list).findByRole("button", { name: "Options for Films per category" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
  expect(requests.some((request) => request.method === "DELETE")).toBe(false);
  await userEvent.click(within(list).getByRole("button", { name: "Delete" }));

  await waitFor(() => {
    expect(router.state.location.search).toBe("");
  });
  expect(requests.some((request) => request.method === "DELETE")).toBe(true);
});
