import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { suggestQuestions } from "@/ask/suggestions";
import type { Table } from "@/connections/knowledge";
import { greeting } from "@/pages/ConnectionsPage";
import { renderAt, stubApi } from "@/test/render";

const PAGILA = {
  id: "c1",
  name: "Pagila",
  dialect: "postgresql",
  status: "ready",
  active_version: 1,
  latest_job: null,
};

test("a question typed on the home page is asked once, on the connection's page", async () => {
  const requests = stubApi({
    "GET /v1/me": {
      status: 200,
      body: { user_id: "u1", tenant_id: "t1", role: "admin", memberships: [] },
    },
    "GET /v1/connections": { status: 200, body: [PAGILA] },
    "GET /v1/connections/c1": { status: 200, body: PAGILA },
    "POST /v1/connections/c1/ask": { status: 200, text: "" },
  });
  const router = renderAt("/");

  await userEvent.type(await screen.findByLabelText("Question"), "How many films are there?{Enter}");

  expect(await screen.findByRole("article", { name: "How many films are there?" })).toBeInTheDocument();
  await waitFor(() => {
    expect(router.state.location.state).toBeNull();
  });
  expect(router.state.location.pathname).toBe("/c/c1");
  expect(requests.filter((request) => request.url.endsWith("/ask"))).toHaveLength(1);
});

test("suggestions name the biggest tables and skip views", () => {
  const table = (ref: string, kind: string, rows: number) =>
    ({ ref, kind, row_estimate: rows }) as Table;

  const questions = suggestQuestions([
    table("public.film", "table", 1_000),
    table("public.sales_by_store", "view", 90_000),
    table("public.film_actor", "table", 5_462),
  ]);

  expect(questions).toEqual([
    "How many rows are in film actor?",
    "Show me 10 rows from film",
    "Show me 10 rows from film actor",
  ]);
  expect(suggestQuestions([])).toEqual([]);
});

test("the greeting follows the clock", () => {
  expect(greeting(new Date(2026, 11, 28, 9))).toBe("Good morning");
  expect(greeting(new Date(2026, 11, 28, 22))).toBe("Good evening");
});
