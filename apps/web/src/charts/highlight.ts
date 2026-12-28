import type { ChartData, StoredChart } from "@/dashboards/types";

/** One written sentence about a chart, worked out here from its rows, or null when there is
 * nothing safe to say. `today` decides which period is still going on. */
export function highlight(
  _chart: StoredChart,
  _data: ChartData,
  _options: { before?: number | null; today?: Date } = {},
): string | null {
  return null;
}
