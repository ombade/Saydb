import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { renderAt, stubApi } from "@/test/render";

const ADMIN = { user_id: "u1", tenant_id: "t1", role: "admin", memberships: [] };
const DEMO = {
  mode: "demo",
  connect_own_database: false,
  sample_name: "Pagila (sample)",
  try_these: ["How many films are in each category?", "Which 10 actors appear in the most films?"],
};
const FULL = { mode: "full", connect_own_database: true, sample_name: null, try_these: [] };
const READING = {
  id: "j1",
  connection_id: "c9",
  kind: "ingest",
  state: "running",
  progress: 0.25,
  done: 5,
  total: 20,
  failed: 0,
  message: "reading tables",
  error: null,
  created_at: "2026-12-24T10:00:00Z",
  updated_at: "2026-12-24T10:00:01Z",
};
const SAMPLE = {
  id: "c9",
  name: "Pagila (sample)",
  dialect: "postgres",
  status: "ready",
  writes_enabled: true,
  write_policy: "self_confirmation",
  privileges: null,
  server_version: "17.5",
  created_at: "2026-12-24T10:00:00Z",
  active_version: "v1",
  warnings: [],
  latest_job: null,
};

test("the login page says it is a public demo", async () => {
  stubApi({ "GET /v1/me": { status: 401 }, "GET /v1/info": { status: 200, body: DEMO } });

  renderAt("/login");

  expect(await screen.findByRole("complementary", { name: "Demo" })).toHaveTextContent(
    "don't type anything private",
  );
});

test("the full app shows no demo banner", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/info": { status: 200, body: FULL },
    "GET /v1/connections": { status: 200, body: [] },
  });

  renderAt("/");

  expect(await screen.findByRole("link", { name: "Connect a database" })).toBeVisible();
  expect(screen.queryByRole("complementary", { name: "Demo" })).toBeNull();
});

test("a new demo workspace gets the sample and goes to it while the schema is read", async () => {
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/info": { status: 200, body: DEMO },
    "GET /v1/connections": { status: 200, body: [] },
    "POST /v1/demo/sample": {
      status: 201,
      body: { ...SAMPLE, active_version: null, latest_job: READING },
    },
    "GET /v1/connections/c9": {
      status: 200,
      body: { ...SAMPLE, active_version: null, latest_job: READING },
    },
    "GET /v1/jobs/j1": { status: 200, body: READING },
  });

  const router = renderAt("/");

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/c/c9");
  });
  expect(await screen.findByText("reading tables")).toBeVisible();
  expect(requests.filter((request) => request.url.endsWith("/v1/demo/sample"))).toHaveLength(1);
});

test("the demo offers no way to connect another database", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/info": { status: 200, body: DEMO },
    "GET /v1/connections": { status: 200, body: [SAMPLE] },
  });

  renderAt("/");

  expect(await screen.findByRole("link", { name: "Pagila (sample)" })).toBeVisible();
  expect(screen.queryByRole("link", { name: "Connect a database" })).toBeNull();
});

test("a sample that can't be connected says why and can be tried again", async () => {
  const limited = {
    error: {
      code: "rate_limited",
      message: "this address has used its 5 sample reads for the day",
      details: { hint: "Try again in 3600 s." },
      trace_id: null,
    },
  };
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/info": { status: 200, body: DEMO },
    "GET /v1/connections": { status: 200, body: [] },
    "POST /v1/demo/sample": [
      { status: 429, body: limited },
      { status: 201, body: SAMPLE },
    ],
    "GET /v1/connections/c9": { status: 200, body: SAMPLE },
  });

  const router = renderAt("/");

  expect(await screen.findByText(/used its 5 sample reads/)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Connect Pagila (sample)" }));
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/c/c9");
  });
  expect(requests.filter((request) => request.url.endsWith("/v1/demo/sample"))).toHaveLength(2);
});

test("a suggested question on the sample is asked with one click", async () => {
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/info": { status: 200, body: DEMO },
    "GET /v1/connections/c9": { status: 200, body: SAMPLE },
    "POST /v1/connections/c9/ask": { status: 200, text: "" },
  });

  renderAt("/c/c9");
  await userEvent.click(
    await screen.findByRole("button", { name: "How many films are in each category?" }),
  );

  await waitFor(() => {
    expect(requests.some((request) => request.method === "POST")).toBe(true);
  });
  const sent = (await requests.find((request) => request.method === "POST")?.json()) as {
    question: string;
  };
  expect(sent.question).toBe("How many films are in each category?");
});

test("suggestions are for the sample only", async () => {
  stubApi({
    "GET /v1/me": { status: 200, body: ADMIN },
    "GET /v1/info": { status: 200, body: { ...DEMO, connect_own_database: true } },
    "GET /v1/connections/c1": { status: 200, body: { ...SAMPLE, id: "c1", name: "Shop" } },
  });

  renderAt("/c/c1");

  expect(await screen.findByLabelText("Question")).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Try these" })).toBeNull();
});
