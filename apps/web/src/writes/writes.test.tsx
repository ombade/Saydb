import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

const ANA = { user_id: "u-ana", tenant_id: "t1", role: "admin", memberships: [] };
const BEN = { ...ANA, user_id: "u-ben", role: "analyst" };
const WRITE = {
  id: "w1234567-0000",
  connection_id: "c1",
  state: "previewed",
  sql: "update sandbox.customer set activebool = false where customer_id = 1",
  sql_hash: "h1",
  preview: {
    affected_rows: 1,
    sample_rows: [{ customer_id: 1, first_name: "MARY", activebool: true }],
    cascades: [],
    triggers: ["last_updated"],
  },
  requested_by: "u-ana",
  approved_by: null,
  approval_kind: null,
  write_policy: "second_person",
  expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
  outcome: null,
  created_at: "2026-12-23T10:00:00Z",
  updated_at: "2026-12-23T10:00:00Z",
};

test("someone other than the requester approves, naming the statement's hash", async () => {
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: BEN },
    "GET /v1/writes": [
      { status: 200, body: [WRITE] },
      { status: 200, body: [] },
    ],
    "POST /v1/writes/w1234567-0000/approve": {
      status: 200,
      body: { ...WRITE, state: "approved", approved_by: "u-ben" },
    },
  });
  renderAt("/approvals");

  const card = await screen.findByRole("article", { name: "Change w1234567" });
  expect(within(card).getByText("MARY")).toBeInTheDocument();
  expect(within(card).getByText("Triggers that will run: last_updated")).toBeInTheDocument();
  expect(within(card).getByText(/expires in \d+:\d\d/)).toBeInTheDocument();
  await userEvent.click(within(card).getByRole("button", { name: "Approve" }));

  await waitFor(() => {
    expect(requests.some((request) => request.url.endsWith("/approve"))).toBe(true);
  });
  const approval = requests.find((request) => request.url.endsWith("/approve"));
  expect(await approval?.json()).toEqual({ sql_hash: "h1" });
  const listing = requests.find((request) => new URL(request.url).pathname.endsWith("/v1/writes"));
  expect(new URL(listing?.url ?? "").searchParams.get("state")).toBe("previewed");
});

test("the requester can't approve their own change under second_person", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ANA },
    "GET /v1/writes": { status: 200, body: [WRITE] },
  });
  renderAt("/approvals");

  const card = await screen.findByRole("article", { name: "Change w1234567" });
  expect(within(card).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Reject" })).toBeInTheDocument();
  expect(within(card).getByText("You asked for this; someone else approves it.")).toBeInTheDocument();
});

test("running an approved change sends an idempotency key", async () => {
  const approved = { ...WRITE, state: "approved", approved_by: "u-ben" };
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ANA },
    "GET /v1/writes": { status: 200, body: [approved] },
    "POST /v1/writes/w1234567-0000/execute": {
      status: 200,
      body: { ...approved, state: "executed", outcome: { affected_rows: 1 } },
    },
  });
  renderAt("/approvals");

  await userEvent.click(await screen.findByRole("button", { name: "Approved" }));
  await userEvent.click(await screen.findByRole("button", { name: "Run the change" }));

  await waitFor(() => {
    expect(requests.some((request) => request.url.endsWith("/execute"))).toBe(true);
  });
  const run = requests.find((request) => request.url.endsWith("/execute"));
  expect(run?.headers.get("idempotency-key")).toMatch(/^[0-9a-f-]{36}$/);
});
