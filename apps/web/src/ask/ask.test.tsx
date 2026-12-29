import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { ResultsTable } from "@/ask/ResultsTable";
import { parseEvents } from "@/ask/stream";
import { renderAt, stubApi } from "@/test/render";

const ADMIN = { user_id: "u1", tenant_id: "t1", role: "admin", memberships: [] };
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

function sse(...events: [string, unknown][]): string {
  return events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join("");
}

const ANSWER = sse(
  ["started", { trace_id: "tr1", conversation_id: "cv1" }],
  ["rewritten", { standalone: "How many films are in each category?" }],
  ["retrieved", { tables: ["public.category", "public.film_category"] }],
  ["sql", { sql: "select c.name, count(*) from category c", explanation: "Counts films per category." }],
  ["rows", { columns: ["name", "films"], rows: [["Action", 64], ["Sports", 74]], truncated: false }],
  ["warnings", []],
  ["done", { assumptions: ["All films, whatever their rating."], glossary_terms: ["category"] }],
);

function base() {
  return {
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "GET /v1/connections/c1/conversations": {
      status: 200,
      body: { conversations: [], next_cursor: null },
    },
  };
}

async function ask(text: string) {
  await userEvent.type(await screen.findByLabelText("Question"), text);
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
}

test("events are split at blank lines; keep-alives are skipped; a partial event waits", () => {
  const text = `: keep-alive\n\n${sse(["started", { trace_id: "t", conversation_id: "c" }])}event: sql\ndata: {"sql"`;

  const { events, rest } = parseEvents(text);

  expect(events).toEqual([{ name: "started", data: { trace_id: "t", conversation_id: "c" } }]);
  expect(rest).toBe('event: sql\ndata: {"sql"');
});

test("an answer shows its steps, SQL, rows and assumptions, and takes feedback", async () => {
  const requests = stubApi({
    ...base(),
    "POST /v1/connections/c1/ask": { status: 200, text: ANSWER },
    "POST /v1/feedback": { status: 200, body: { trace_id: "tr1", correct: true } },
    "POST /v1/connections/c1/verified-queries": { status: 201, body: { id: "q1" } },
  });
  renderAt("/c/c1");

  await ask("films per category?");

  const turn = await screen.findByRole("article", { name: "films per category?" });
  expect(await within(turn).findByText("Action")).toBeInTheDocument();
  expect(within(turn).getByText("Understood as: How many films are in each category?")).toBeInTheDocument();
  expect(within(turn).getByText("Tables: public.category, public.film_category")).toBeInTheDocument();
  expect(within(turn).getByText("Counts films per category.")).toBeInTheDocument();
  expect(within(turn).getByText("All films, whatever their rating.")).toBeInTheDocument();
  expect(within(turn).getByText("Glossary terms used: category")).toBeInTheDocument();
  expect(within(turn).queryByRole("button", { name: "Save as verified query" })).not.toBeInTheDocument();
  expect(within(turn).getByRole("link", { name: "Show trace" })).toHaveAttribute("href", "/traces/tr1");

  await userEvent.click(within(turn).getByRole("button", { name: "Yes" }));
  await waitFor(() => {
    expect(within(turn).getByRole("button", { name: "Yes" })).toHaveAttribute("aria-pressed", "true");
  });
  await userEvent.click(within(turn).getByRole("button", { name: "Save as verified query" }));
  expect(await within(turn).findByText("Saved as a verified query")).toBeInTheDocument();
  const saved = requests.find((request) => request.url.endsWith("/verified-queries"));
  expect(await saved?.json()).toEqual({ trace_id: "tr1" });

  const asked = requests.find((request) => request.url.endsWith("/ask"));
  expect(await asked?.json()).toMatchObject({ question: "films per category?" });
  expect(asked?.headers.get("x-requested-with")).toBe("dbsay");
});

test("rows can be seen as a chart, and a question goes back in the box to be changed", async () => {
  const requests = stubApi({ ...base(), "POST /v1/connections/c1/ask": { status: 200, text: ANSWER } });
  renderAt("/c/c1");
  await ask("films per category?");
  const turn = await screen.findByRole("article", { name: "films per category?" });

  await userEvent.click(await within(turn).findByRole("button", { name: "Show as chart" }));
  expect(await within(turn).findByRole("figure", { name: /^films per category\?/ })).toBeInTheDocument();
  expect(within(turn).queryByRole("table")).not.toBeInTheDocument();
  await userEvent.click(within(turn).getByRole("button", { name: "Show as table" }));
  expect(within(turn).getByRole("table")).toBeInTheDocument();

  await userEvent.click(within(turn).getByRole("button", { name: "Change and send again" }));
  const box = screen.getByLabelText("Question");
  expect(box).toHaveFocus();
  expect(box).toHaveValue("films per category?");
  expect(requests.filter((request) => request.url.endsWith("/ask"))).toHaveLength(1);
});

test("an answer about the tables draws them and offers questions to go on with", async () => {
  const table = { kind: "table", description: null, description_source: "none", row_estimate: 1000, columns: [] };
  const requests = stubApi({
    ...base(),
    "GET /v1/connections/c1/schema": {
      status: 200,
      body: {
        version_id: "v1",
        tables: ["public.film", "public.language", "public.actor"].map((ref) => ({ ...table, ref })),
        relationships: [],
      },
    },
    "POST /v1/connections/c1/ask": [
      {
        status: 200,
        text: sse(
          ["started", { trace_id: "tr1", conversation_id: "cv1" }],
          [
            "schema_answer",
            {
              text: "Films to rent.\n\nEach has a language.",
              tables: ["public.film", "public.language", "public.gone"],
              follow_ups: ["How many films?"],
            },
          ],
        ),
      },
      { status: 200, text: ANSWER },
    ],
  });
  renderAt("/c/c1");

  await ask("what is in film?");

  const turn = await screen.findByRole("article", { name: "what is in film?" });
  expect(await within(turn).findByText("Films to rent.")).toBeInTheDocument();
  expect(await within(turn).findByRole("button", { name: /^public.film,/ })).toBeInTheDocument();
  expect(within(turn).queryByRole("button", { name: /^public.actor/ })).not.toBeInTheDocument();
  await userEvent.click(within(turn).getByRole("button", { name: "How many films?" }));
  expect(await screen.findByRole("article", { name: "How many films?" })).toBeInTheDocument();
  const [, second] = requests.filter((request) => request.url.endsWith("/ask"));
  expect(await second?.json()).toMatchObject({ question: "How many films?", conversation_id: "cv1" });
});

test("a clarification offers its options, and choosing one continues the conversation", async () => {
  const requests = stubApi({
    ...base(),
    "POST /v1/connections/c1/ask": [
      {
        status: 200,
        text: sse(
          ["started", { trace_id: "tr1", conversation_id: "cv1" }],
          [
            "clarification",
            {
              question: "rentals by store",
              clarifying_question: "Which year?",
              options: ["2005", "2006"],
              reason: "incomplete",
              sql: null,
              trace_id: "tr1",
            },
          ],
        ),
      },
      { status: 200, text: ANSWER },
    ],
  });
  renderAt("/c/c1");

  await ask("rentals by store");
  await userEvent.click(await screen.findByRole("button", { name: "2005" }));

  expect(await screen.findByRole("article", { name: "2005" })).toBeInTheDocument();
  const asks = requests.filter((request) => request.url.endsWith("/ask"));
  const second = (await asks[1]?.json()) as { question: string; conversation_id?: string };
  expect(second).toMatchObject({ question: "2005", conversation_id: "cv1" });
});

test("a refusal before the stream shows the API's message and hint", async () => {
  stubApi({
    ...base(),
    "POST /v1/connections/c1/ask": {
      status: 429,
      body: {
        error: {
          code: "budget_exceeded",
          message: "this workspace has used its questions for today",
          details: { hint: "The budget resets at midnight UTC." },
          trace_id: null,
        },
      },
    },
  });
  renderAt("/c/c1");

  await ask("films?");

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("this workspace has used its questions for today");
  expect(alert).toHaveTextContent("The budget resets at midnight UTC.");
});

test("without a schema the page points to the Schema tab", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/connections/c1": { status: 200, body: { ...PAGILA, active_version: null } },
  });
  renderAt("/c/c1");

  expect(await screen.findByRole("link", { name: /Read it on the Schema tab/ })).toBeInTheDocument();
});

test("a thousand rows put only the rows in view in the page", () => {
  const rows = Array.from({ length: 1000 }, (_, index) => [index, null]);

  render(<ResultsTable columns={["n", "note"]} rows={rows} truncated />);

  expect(screen.getAllByRole("row").length).toBeLessThan(40);
  expect(screen.getByText("1,000 rows, cut at the row limit")).toBeInTheDocument();
  expect(screen.getAllByText("—").length).toBeGreaterThan(0);
});

test("an answer with rows can go on a dashboard, titled with the question", async () => {
  stubApi({
    ...base(),
    "POST /v1/connections/c1/ask": { status: 200, text: ANSWER },
    "GET /v1/dashboards": { status: 200, body: [] },
  });
  renderAt("/c/c1");

  await ask("films per category?");
  await userEvent.click(await screen.findByRole("button", { name: "Add to dashboard" }));

  const dialog = await screen.findByRole("dialog", { name: "Add to a dashboard" });
  expect(await within(dialog).findByLabelText("Title of the chart")).toHaveValue("films per category?");
});

test("an answer without rows can't go on a dashboard", async () => {
  stubApi({
    ...base(),
    "POST /v1/connections/c1/ask": {
      status: 200,
      text: ANSWER.replace('[["Action",64],["Sports",74]]', "[]"),
    },
  });
  renderAt("/c/c1");

  await ask("films per category?");

  expect(await screen.findByRole("link", { name: "Open in the SQL editor" })).toBeInTheDocument();
  expect(await screen.findByText("0 rows")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add to dashboard" })).not.toBeInTheDocument();
});
