import type { Category, Grid, Series } from "@/charts/grid";
import type { ClickedValue, Selection } from "@/dashboards/types";

/** On paper and in a high contrast theme the colours of the dark theme would vanish. */
export const READABLE =
  "print:[--border:#ddd] print:[--border-strong:#888] print:[--card:white] print:[--chart-high:#0e3d7e] print:[--chart-low:#cce3fd] print:[--foreground:black] print:[--muted:#eee] print:[--muted-foreground:#444] forced-colors:[--border:GrayText] forced-colors:[--border-strong:CanvasText] forced-colors:[--card:Canvas] forced-colors:[--foreground:CanvasText] forced-colors:[--muted:Canvas] forced-colors:[--muted-foreground:CanvasText]";

/** Marks step back without moving. Text is left alone, so it stays readable. */
export const FADE = "transition-opacity duration-150";
export const DIM = 0.3;

/** The outline of a mark that has the keyboard. */
export const RING =
  "group-focus-visible/mark:[stroke:var(--foreground)] group-focus-visible/mark:[stroke-width:2px]";

/** What every kind of chart drawn from a grid takes. */
export interface GridChartProps {
  grid: Grid;
  width: number;
  height: number;
  chartId: string;
  selected?: Selection | null | undefined;
  onSelect?: ((selection: Selection) => void) | undefined;
}

/** The filters of a bar or a cell: its category and its series, as far as they have a column.
 * "Other" is many values at once, so it has none. */
export function filtersOf(category: Category, series: Series): ClickedValue[] | null {
  const filters = [category.filter, series.filter].filter((filter) => filter !== null);
  return series.other || filters.length === 0 ? null : filters;
}

export function markLabel(category: Category, series: Series): string {
  if (!series.filter) {
    return category.label;
  }
  return category.filter ? `${category.label}, ${series.name}` : series.name;
}

const ROUND = 4;

/** A bar from the baseline to its value, round only at the end that carries the value. */
export function barPath(
  x: number,
  y: number,
  width: number,
  height: number,
  end: "top" | "bottom" | "left" | "right",
): string {
  const upright = end === "top" || end === "bottom";
  const r = Math.min(ROUND, (upright ? width : height) / 2, upright ? height : width);
  const [right, bottom] = [x + width, y + height];
  switch (end) {
    case "top":
      return `M${x} ${bottom}V${y + r}Q${x} ${y} ${x + r} ${y}H${right - r}Q${right} ${y} ${right} ${y + r}V${bottom}z`;
    case "bottom":
      return `M${x} ${y}V${bottom - r}Q${x} ${bottom} ${x + r} ${bottom}H${right - r}Q${right} ${bottom} ${right} ${bottom - r}V${y}z`;
    case "right":
      return `M${x} ${y}H${right - r}Q${right} ${y} ${right} ${y + r}V${bottom - r}Q${right} ${bottom} ${right - r} ${bottom}H${x}z`;
    case "left":
      return `M${right} ${y}H${x + r}Q${x} ${y} ${x} ${y + r}V${bottom - r}Q${x} ${bottom} ${x + r} ${bottom}H${right}z`;
  }
}
