import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { detailText } from "@/pages/AuditPage";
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

  const left = (await screen.findByText("Questions left today")).parentElement;
  expect(left).toHaveTextContent("988 of 1,000");
  expect(screen.getByRole("cell", { name: "51,000" })).toBeInTheDocument();
});

test("the audit log names members and shows each event", async () => {
  stubApi({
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

  const row = (await screen.findByRole("cell", { name: "approved" })).closest("tr");
  expect(row).not.toBeNull();
  expect(within(row as HTMLElement).getByText("Ben")).toBeInTheDocument();
  expect(within(row as HTMLElement).getByText("w1234567")).toBeInTheDocument();
});

test("write events show their statement and row count, not the whole request", () => {
  const details = {
    sql: "UPDATE sandbox.customer SET activebool = TRUE WHERE customer_id = 1",
    outcome: { affected_rows: 1, transaction_id: "8167" },
    sql_hash: "37f6",
  };
  expect(detailText(details)).toBe(
    "UPDATE sandbox.customer SET activebool = TRUE WHERE customer_id = 1 (1 rows)",
  );
  expect(detailText({ role: "analyst" })).toBe('{"role":"analyst"}');
});
