import { newChartId, sizeOf } from "@/dashboards/builder/layout";
import {
  type Contents,
  type DashboardEdit,
  MAX_CHARTS,
  type StoredChart,
} from "@/dashboards/types";

export const MIN_WIDTH = 3;
export const MAX_WIDTH = 12;
export const MAX_HEIGHT = 3;
const MAX_TITLE = 120;

export type LeftOut = DashboardEdit["left_out"][number];

export const within = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

/** Puts a chart at `place` in the list, counted without the chart itself. */
export function moveChart(contents: Contents, id: string, place: number): Contents {
  const from = contents.charts.findIndex((chart) => chart.id === id);
  const chart = contents.charts[from];
  const to = within(place, 0, contents.charts.length - 1);
  if (!chart || from === to) {
    return contents;
  }
  const charts = contents.charts.filter((other) => other.id !== id);
  charts.splice(to, 0, chart);
  return { ...contents, charts };
}

export function changeChart(
  contents: Contents,
  id: string,
  change: Partial<Omit<StoredChart, "id">>,
): Contents {
  return {
    ...contents,
    charts: contents.charts.map((chart) => (chart.id === id ? { ...chart, ...change } : chart)),
  };
}

export function resizeChart(contents: Contents, id: string, width: number, height: number): Contents {
  const size = { width: within(width, MIN_WIDTH, MAX_WIDTH), height: within(height, 1, MAX_HEIGHT) };
  const chart = contents.charts.find((item) => item.id === id);
  if (!chart || (chart.width === size.width && chart.height === size.height)) {
    return contents;
  }
  return changeChart(contents, id, size);
}

export function removeChart(contents: Contents, id: string): Contents {
  return { ...contents, charts: contents.charts.filter((chart) => chart.id !== id) };
}

/** A copy right after the original. */
export function duplicateChart(contents: Contents, id: string, newId: string): Contents {
  const from = contents.charts.findIndex((chart) => chart.id === id);
  const chart = contents.charts[from];
  if (!chart || contents.charts.length >= MAX_CHARTS) {
    return contents;
  }
  const charts = [...contents.charts];
  charts.splice(from + 1, 0, {
    ...chart,
    id: newId,
    title: `${chart.title} (copy)`.slice(0, MAX_TITLE),
  });
  return { ...contents, charts };
}

/** One id for each of `count` new charts. Made before the change, because undoing and repeating
 * a change has to give the same chart. */
export function newIds(contents: Contents, count: number): string[] {
  const taken = contents.charts.map((chart) => chart.id);
  for (let made = 0; made < count; made += 1) {
    taken.push(newChartId(taken));
  }
  return taken.slice(contents.charts.length);
}

/** Applies what the model proposed. `ids` has one unused id per edit. A replaced chart keeps its
 * id, place, size and colour. What doesn't fit on the dashboard comes back in `leftOut`. */
export function applyEdits(
  contents: Contents,
  edits: DashboardEdit["edits"],
  ids: string[],
): { contents: Contents; leftOut: LeftOut[] } {
  let charts = contents.charts;
  const leftOut: LeftOut[] = [];
  // Removals first, so "replace these two with one" also works on a full dashboard.
  for (const edit of edits.filter(({ action }) => action === "remove")) {
    charts = charts.filter((chart) => chart.id !== edit.target);
  }
  edits.forEach((edit, index) => {
    const planned = edit.chart;
    if (!planned || edit.action === "remove") {
      return;
    }
    if (edit.action === "replace") {
      charts = charts.map((chart) =>
        chart.id === edit.target
          ? {
              ...planned,
              id: chart.id,
              width: chart.width,
              height: chart.height,
              colour: chart.colour,
            }
          : chart,
      );
    } else if (charts.length >= MAX_CHARTS) {
      leftOut.push({ title: planned.title, reason: `A dashboard holds at most ${MAX_CHARTS} charts.` });
    } else {
      charts = [...charts, { ...planned, id: ids[index] ?? newChartId([]), ...sizeOf(planned.kind) }];
    }
  });
  const same =
    charts.length === contents.charts.length &&
    charts.every((chart, index) => chart === contents.charts[index]);
  return { contents: same ? contents : { ...contents, charts }, leftOut };
}
