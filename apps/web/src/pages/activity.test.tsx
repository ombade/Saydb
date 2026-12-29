import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { shownAs, summaryOf } from "@/pages/audit-events";
import { everyDay } from "@/pages/UsagePage";
import { renderAt, stubApi } from "@/test/render";

const ANA = { user_id: "u-ana", tenant_id: "t1", role: "admin", memberships: [] };

test("usage shows today's numbers against the limits", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ANA },
    "GET /v1/usage": {
      status: 200,
      body: {
        today: { day: "2026-12-23", questions: 12, llm_calls: 40, tokens: 51_000 },
        daily_questions: 1000,
        daily_tokens: 5_000_000,
        questions_left: 988,
        tokens_left: 4_949_000,
        days: [{ day: "2026-12-23", questions: 12, llm_calls: 40, tokens: 51_000 }],
      },
    },
  });
  renderAt("/usage");

  const bar = await screen.findByRole("progressbar", { name: "Questions today" });
  expect(bar).toHaveAttribute("aria-valuetext", "12 of 1,000");
  expect(screen.getByText("988 left of 1,000")).toBeInTheDocument();
  expect(screen.getByText("51,000", { selector: "td" })).toBeInTheDocument();
});

test("days without a question get an empty bar", () => {
  const used = { day: "2026-12-01", questions: 3, llm_calls: 9, tokens: 100 };

  const days = everyDay([used], "2026-12-23");

  expect(days).toHaveLength(30);
  expect(days[0]?.day).toBe("2026-11-24");
  expect(days.at(-1)).toEqual({ day: "2026-12-23", questions: 0, llm_calls: 0, tokens: 0 });
  expect(days).toContainEqual(used);
});

test("the audit log names members, narrows to one of them, and opens an event", async () => {
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ANA },
    "GET /v1/members": {
      status: 200,
      body: [{ user_id: "u-ben", name: "Ben", role: "analyst", joined_at: "2026-12-22T10:00:00Z" }],
    },
    "GET /v1/audit": {
      status: 200,
      body: [
        {
          id: 7,
          at: "2026-12-23T10:05:00Z",
          actor: "u-ben",
          action: "approved",
          subject: "w1234567-0000",
          details: { approval_kind: "second_person" },
        },
      ],
    },
  });
  renderAt("/audit");

  const row = (await screen.findByRole("cell", { name: "Change approved" })).closest("tr");
  expect(row).not.toBeNull();
  expect(within(row as HTMLElement).getByRole("cell", { name: "Ben" })).toBeInTheDocument();
  await userEvent.click(within(row as HTMLElement).getByRole("button"));
  expect(screen.getByText("w1234567-0000")).toBeInTheDocument();

  await userEvent.selectOptions(screen.getByLabelText("Who"), "Ben");
  await waitFor(() => {
    expect(requests.some((request) => request.url.includes("actor=u-ben"))).toBe(true);
  });
});

test("a trace shows its stages with their times, and opens one", async () => {
  const span = { inputs: {}, outputs: {}, prompts: [], models: [], llm_calls: 0, tool_calls: 0, input_tokens: 0, output_tokens: 0, error: null };
  stubApi({
    "GET /v1/me": { status: 200, body: ANA },
    "GET /v1/traces/t1": {
      status: 200,
      body: {
        id: "t1",
        connection_id: "c1",
        created_at: "2026-12-23T10:00:00Z",
        caller: "u-ana",
        question: "How many films?",
        standalone_question: null,
        outcome: "answer",
        feedback: true,
        spans: [
          { ...span, name: "retrieve", started_at: "2026-12-23T10:00:00Z", duration_ms: 40 },
          {
            ...span,
            name: "generate",
            started_at: "2026-12-23T10:00:00.040Z",
            duration_ms: 1960,
            llm_calls: 2,
            models: ["m-1"],
            outputs: { sql: "select count(*) from film" },
          },
        ],
      },
    },
  });
  renderAt("/traces/t1");

  expect(await screen.findByText("Marked right")).toBeInTheDocument();
  expect(screen.getByText("2.0 s", { selector: "dd" })).toBeInTheDocument();
  const slow = screen.getByRole("button", { name: /Write the query.*slowest/ });
  await userEvent.click(slow);
  expect(screen.getByText("m-1")).toBeInTheDocument();
});

test("write events show their statement and row count, not the whole request", () => {
  const details = {
    sql: "UPDATE sandbox.customer SET activebool = TRUE WHERE customer_id = 1",
    outcome: { affected_rows: 1, transaction_id: "8167" },
    sql_hash: "37f6",
  };
  expect(summaryOf(details)).toBe(
    "UPDATE sandbox.customer SET activebool = TRUE WHERE customer_id = 1 (1 row)",
  );
  expect(summaryOf({ role: "analyst", was: null })).toBe("role: analyst");
  expect(shownAs("something.new").text).toBe("something.new");
});
