import type { ChartData, Dashboard, StoredChart } from "@/dashboards/types";

export function chart(id: string, change: Partial<StoredChart> = {}): StoredChart {
  return {
    id,
    title: `Chart ${id}`,
    kind: "bar",
    sql: `select ${id}`,
    x: "category",
    y: ["revenue"],
    series: null,
    date_column: "public.payment.payment_date",
    format: "money",
    width: 6,
    height: 2,
    ...change,
  };
}

export function dashboard(change: Partial<Dashboard> = {}): Dashboard {
  const charts = change.charts ?? [chart("a"), chart("b")];
  return {
    id: "d1",
    title: "Sales",
    connection_id: "c1",
    connection_name: "Pagila",
    owner_name: "Ada",
    mine: true,
    can_edit: true,
    shared: false,
    chart_count: charts.length,
    created_at: "2026-12-28T10:00:00Z",
    updated_at: "2026-12-28T10:00:00Z",
    request: "Sales overview",
    range: { preset: "all", start: null, end: null },
    version: 1,
    charts,
    ...change,
  };
}

export function chartData(change: Partial<ChartData> = {}): ChartData {
  return {
    columns: [
      { name: "category", column: "public.category.name", unit: null },
      { name: "revenue", column: null, unit: null },
    ],
    rows: [
      ["Action", "4375.85"],
      ["Sports", "5314.21"],
    ],
    truncated: false,
    sql: "select 1",
    elapsed_ms: 5,
    warnings: [],
    range_applied: null,
    narrowed_by: [],
    has_rows_behind: true,
    ...change,
  };
}
