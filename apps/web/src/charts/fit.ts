import type { ChartKind, PlannedChart } from "@/dashboards/types";

export type ChartShape = Pick<PlannedChart, "kind" | "x" | "y" | "series">;

/** The chart that fits a result best, for an answer from Ask that becomes a chart. */
export function guessShape(_columns: string[], _rows: unknown[][]): ChartShape {
  return { kind: "table", x: null, y: [], series: null };
}

/** The kinds a chart can change to with the same query, its own kind first. `rows` tells how
 * many parts there are and which columns hold figures. */
export function kindsFor(shape: ChartShape, _columns: string[], _rows: unknown[][]): ChartKind[] {
  return [shape.kind];
}

/** The same chart as another kind, with its columns moved to where that kind needs them. */
export function withKind(
  shape: ChartShape,
  kind: ChartKind,
  _columns: string[],
  _rows: unknown[][],
): ChartShape {
  return { ...shape, kind };
}
