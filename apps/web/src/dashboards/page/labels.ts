import { ApiError } from "@/api/client";
import type { ChartData, Selection } from "@/dashboards/types";

const SAYS_NOTHING = new Set(["name", "title", "label", "id", "code"]);

function words(name: string): string {
  const text = name.replaceAll("_", " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "public.category.name" is "Category", "public.film.rating" is "Rating". */
export function columnLabel(column: string): string {
  const parts = column.split(".");
  const name = parts.at(-1) ?? column;
  const table = parts.at(-2);
  if (table && SAYS_NOTHING.has(name.toLowerCase())) {
    return words(table);
  }
  return words(name.replace(/_id$/i, ""));
}

export function selectionLabel(selection: Selection): string {
  const columns = [...new Set(selection.filters.map(({ column }) => columnLabel(column)))];
  return `${columns.join(", ")}: ${selection.label}`;
}

export function sameSelection(left: Selection, right: Selection): boolean {
  return (
    left.chartId === right.chartId && JSON.stringify(left.filters) === JSON.stringify(right.filters)
  );
}

/** What someone has to know to read a chart next to the others, because the figures of two
 * charts can cover different data (ADR 0008). `filters` are the ones this chart was sent. */
export function notesFor(data: ChartData, filters: Selection["filters"]): string[] {
  const missed = filters.filter(({ column }) => !data.narrowed_by.includes(column));
  const notes: string[] = [];
  if (missed.length > 0) {
    const columns = [...new Set(missed.map(({ column }) => columnLabel(column)))];
    notes.push(`Not narrowed by ${columns.join(" or ")}`);
  }
  if (data.range_applied === false) {
    notes.push("Date range doesn't apply");
  }
  if (data.truncated) {
    notes.push(`Shows the first ${data.rows.length.toLocaleString()} rows only`);
  }
  return notes;
}

/** Whether the viewer may not read a table of this chart. */
export function isTableRefused(error: Error): boolean {
  return error instanceof ApiError && error.code === "guard_rejected" && error.rule === "table";
}
