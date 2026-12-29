import type { ChartData, ClickedValue, Selection } from "@/dashboards/types";
import { isDateText } from "@/charts/format";

type Column = ChartData["columns"][number];

/** What a click on `value` filters by, or null when its column can't be filtered on. */
export function filterFor(column: Column | undefined, value: unknown): ClickedValue | null {
  if (!column?.column) {
    return null;
  }
  if (value === null || value === undefined) {
    return { column: column.column, values: [null] };
  }
  if (column.unit) {
    return isDateText(value)
      ? { column: column.column, unit: column.unit, start: value.slice(0, 10), values: [] }
      : null;
  }
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? { column: column.column, values: [value] }
    : null;
}

const written = (filter: ClickedValue) =>
  JSON.stringify([filter.column, filter.unit ?? null, filter.start ?? null, filter.values]);

export function sameFilters(one: ClickedValue[], other: ClickedValue[]): boolean {
  const [left, right] = [one, other].map((filters) => filters.map(written).sort().join());
  return left === right;
}

export function isSelected(
  selected: Selection | null | undefined,
  chartId: string,
  filters: ClickedValue[] | null,
): boolean {
  return (
    selected?.chartId === chartId && filters !== null && sameFilters(selected.filters, filters)
  );
}
