import type { Dashboard, DashboardPlan, DashboardSummary, Form, PlannedChart } from "@/dashboards/types";

/** Replies of the API, for the tests of the list and the build flow. */

export const me = (role: "admin" | "analyst") => ({
  status: 200,
  body: { user_id: "u1", tenant_id: "t1", role, memberships: [] },
});

export const PAGILA = {
  id: "c1",
  name: "Pagila",
  dialect: "postgres",
  status: "ready",
  active_version: "v1",
};

export function summary(changes: Partial<DashboardSummary> = {}): DashboardSummary {
  return {
    id: "d1",
    title: "Sales overview",
    connection_id: "c1",
    connection_name: "Pagila",
    owner_name: "Ada",
    mine: true,
    can_edit: true,
    shared: false,
    chart_count: 6,
    updated_at: "2026-12-28T10:00:00Z",
    ...changes,
  };
}

export function dashboard(changes: Partial<Dashboard> = {}): Dashboard {
  return {
    ...summary(),
    request: "",
    range: { preset: "last_30_days" },
    charts: [],
    version: 1,
    created_at: "2026-12-28T10:00:00Z",
    ...changes,
  };
}

export function chart(title: string, kind: PlannedChart["kind"]): PlannedChart {
  return { title, kind, sql: `select 1 as "${title}"`, x: null, y: [], series: null, date_column: null, format: "number" };
}

export const FORM: Form = {
  trace_id: "tr1",
  questions: [
    { question: "Which period?", options: ["This year", "Last 12 months"], suggested: "Last 12 months", term: null },
    {
      question: "What counts as revenue?",
      options: ["Payments received", "Rental rate"],
      suggested: "Payments received",
      term: "revenue",
    },
  ],
};

export const PLAN: DashboardPlan = {
  trace_id: "tr2",
  title: "Sales for the CEO",
  period: "last_12_months",
  charts: [chart("Revenue by month", "line"), chart("Total revenue", "number"), chart("Top films", "bar")],
  left_out: [{ title: "Profit", reason: "No table holds costs." }],
  assumptions: ["Refunds are not counted."],
};
