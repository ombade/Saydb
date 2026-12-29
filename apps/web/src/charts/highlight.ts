import { changeFrom } from "@/charts/change";
import { dayNumber, dayOf, type Format, formatDate, formatValue, toNumber, type Unit } from "@/charts/format";
import { columnIndex, type Grid, gridOf } from "@/charts/grid";
import { isoDay } from "@/dashboards/period";
import type { ChartData, StoredChart } from "@/dashboards/types";

/** One written sentence about a chart, worked out here from its rows, or null when there is
 * nothing safe to say. `today` decides which period is still going on. */
export function highlight(
  chart: StoredChart,
  data: ChartData,
  { before = null, today = new Date() }: { before?: number | null; today?: Date } = {},
): string | null {
  switch (chart.kind) {
    case "number":
      return sinceBefore(figureOf(chart, data), before, chart.format);
    case "line":
    case "area":
    case "bar":
    case "pie":
    case "donut": {
      const grid = gridOf(chart, data);
      if (grid?.series.length !== 1) {
        return null;
      }
      const unit = data.columns[columnIndex(data, chart.x)]?.unit;
      if (grid.time) {
        return unit ? lastPeriods(grid, unit, today) : null;
      }
      return chart.kind === "line" || chart.kind === "area" || data.truncated ? null : leader(grid);
    }
    default:
      return null;
  }
}

/** The figure of a number chart. */
export function figureOf(chart: Pick<StoredChart, "y">, data: ChartData): number | null {
  const named = columnIndex(data, chart.y[0]);
  return toNumber(data.rows[0]?.[Math.max(0, named)]);
}

function sinceBefore(now: number | null, before: number | null, format: Format): string | null {
  const change = now === null ? null : changeFrom(before, now, format);
  if (!change) {
    return null;
  }
  return change.direction === "same"
    ? "About the same as the period before."
    : `${change.direction === "up" ? "Up" : "Down"} ${change.amount} on the period before.`;
}

/** The first day after the period that starts on `day`. */
function periodEnd(day: number, unit: Unit): number {
  const start = dayOf(day);
  const months = { day: 0, week: 0, month: 1, quarter: 3, year: 12 }[unit];
  const days = { day: 1, week: 7, month: 0, quarter: 0, year: 0 }[unit];
  return dayNumber(
    isoDay(new Date(start.getFullYear(), start.getMonth() + months, start.getDate() + days)),
  );
}

function lastPeriods(grid: Grid, unit: Unit, today: Date): string | null {
  const now = dayNumber(isoDay(today));
  const complete = grid.categories.flatMap(({ day }, index) => {
    const value = grid.series[0]?.values[index] ?? null;
    return day !== null && value !== null && periodEnd(day, unit) <= now ? [{ day, value }] : [];
  });
  const [before, last] = complete.slice(-2);
  // Two rows for one period mean the figures aren't per period.
  if (!before || !last || new Set(complete.map((period) => period.day)).size < complete.length) {
    return null;
  }
  const ratio = timesMore(before.value, last.value, grid.format);
  const change = changeFrom(before.value, last.value, grid.format);
  if (!change) {
    return null;
  }
  const name = (day: number) => formatDate(isoDay(dayOf(day)), unit);
  const earlier = name(before.day).replace(/^Week/, "week");
  if (ratio !== null) {
    return `${name(last.day)} was ${ratio} times ${earlier}.`;
  }
  return change.direction === "same"
    ? `${name(last.day)} was about the same as ${earlier}.`
    : `${name(last.day)} was ${change.amount} ${change.direction === "up" ? "above" : "below"} ${earlier}.`;
}

/** From ten times on, "3,793% more" is harder to read than the ratio. */
function timesMore(before: number, now: number, format: Format): string | null {
  return format !== "percent" && before > 0 && now / before >= 10
    ? formatValue(Math.round(now / before), "number")
    : null;
}

function leader(grid: Grid): string | null {
  const ranked = grid.categories
    .flatMap(({ label, raw }, index) => {
      const value = grid.series[0]?.values[index] ?? null;
      return value === null ? [] : [{ label, value, named: raw !== null && raw !== undefined }];
    })
    .sort((a, b) => b.value - a.value);
  const [first, second, third] = ranked;
  if (!first?.named || !second || first.label === second.label || first.value <= 0) {
    return null;
  }
  const value = formatValue(first.value, grid.format);
  if (first.value === second.value) {
    return third?.value === first.value || !second.named
      ? null
      : `${first.label} and ${second.label} lead with ${value} each.`;
  }
  const ratio = second.named ? timesMore(second.value, first.value, grid.format) : null;
  if (ratio !== null) {
    return `${first.label} leads with ${value}, ${ratio} times ${second.label}.`;
  }
  const lead = second.named ? changeFrom(second.value, first.value, grid.format) : null;
  if (!lead) {
    return `${first.label} leads with ${value}.`;
  }
  return lead.direction === "same"
    ? `${first.label} leads with ${value}, just ahead of ${second.label}.`
    : `${first.label} leads with ${value}, ${lead.amount} more than ${second.label}.`;
}
