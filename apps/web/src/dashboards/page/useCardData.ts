import { figureOf } from "@/charts/highlight";
import { daysBefore } from "@/dashboards/period";
import { useChartData } from "@/dashboards/queries";
import type { Between, ClickedValue, StoredChart } from "@/dashboards/types";

/** A chart's data and, for a number, the same figure in the days before the range. */
export function useCardData(
  dashboardId: string,
  chart: StoredChart,
  range: Between | null,
  filters: ClickedValue[],
  stored: boolean,
) {
  const query = useChartData(dashboardId, chart, { range, filters }, stored);
  const earlier = chart.kind === "number" ? daysBefore(range) : null;
  const current = query.data !== undefined && !query.isPlaceholderData;
  const compares = earlier !== null && current && query.data.range_applied === true;
  const previous = useChartData(dashboardId, chart, { range: earlier, filters }, stored && compares);
  const before =
    compares && previous.data && !previous.isPlaceholderData ? figureOf(chart, previous.data) : null;
  return { query, before };
}
