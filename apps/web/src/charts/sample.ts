import type { ChartData, StoredChart } from "@/dashboards/types";

type Column = ChartData["columns"][number];

/** A result as the API sends it, for tests. */
export function result(
  columns: (string | Partial<Column>)[],
  rows: unknown[][],
  more: Partial<ChartData> = {},
): ChartData {
  return {
    columns: columns.map((column) => ({
      name: "",
      column: null,
      unit: null,
      ...(typeof column === "string" ? { name: column } : column),
    })),
    rows,
    elapsed_ms: 3,
    has_rows_behind: true,
    narrowed_by: [],
    range_applied: null,
    sql: "SELECT 1",
    truncated: false,
    warnings: [],
    ...more,
  };
}

export function chartOf(kind: StoredChart["kind"], more: Partial<StoredChart> = {}): StoredChart {
  return {
    id: "c1",
    title: "Rentals",
    kind,
    sql: "SELECT 1",
    x: null,
    y: [],
    series: null,
    date_column: null,
    format: "number",
    width: 6,
    height: 2,
    ...more,
  };
}

export const MONTH: Partial<Column> = { name: "month", column: "public.rental.rental_date", unit: "month" };
export const CATEGORY: Partial<Column> = { name: "category", column: "public.category.name" };
