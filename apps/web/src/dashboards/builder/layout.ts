import type { ChartKind, PlannedChart, StoredChart } from "@/dashboards/types";

const FULL_WIDTH = 12;

/** An id no chart in `taken` has. `crypto.randomUUID` is missing on plain HTTP, so not that. */
export function newChartId(taken: string[]): string {
  let id: string;
  do {
    const [first = 0, second = 0] = crypto.getRandomValues(new Uint32Array(2));
    id = `c${first.toString(36)}${second.toString(36)}`;
  } while (taken.includes(id));
  return id;
}

export function sizeOf(kind: ChartKind): Pick<StoredChart, "width" | "height"> {
  return kind === "number" ? { width: 3, height: 1 } : { width: 6, height: 2 };
}

const overTime = (chart: PlannedChart) => chart.kind === "line" || chart.kind === "area";

/** Planned charts with an id and a size: number cards first, then the rest in their order. When
 * the only chart over time leads the rest, it gets the whole row. */
export function arrange(charts: PlannedChart[]): StoredChart[] {
  const numbers = charts.filter((chart) => chart.kind === "number");
  const others = charts.filter((chart) => chart.kind !== "number");
  const lone = others.filter(overTime).length === 1 ? others.find(overTime) : undefined;
  const placed: StoredChart[] = [];
  for (const chart of [...numbers, ...others]) {
    const size = sizeOf(chart.kind);
    placed.push({
      ...chart,
      ...size,
      width: chart === lone && chart === others[0] ? FULL_WIDTH : size.width,
      id: newChartId(placed.map((earlier) => earlier.id)),
    });
  }
  return placed;
}
