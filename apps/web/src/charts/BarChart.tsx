import { Columns } from "@/charts/Columns";
import type { Grid } from "@/charts/grid";
import type { GridChartProps } from "@/charts/marks";
import { rankOf } from "@/charts/order";
import { HorizontalBars } from "@/charts/HorizontalBars";
import { textWidth } from "@/charts/text";

/** Columns when the names fit under them, otherwise bars with the names beside them. */
export function BarChart(props: GridChartProps) {
  return lyingDown(props.grid, props.width) ? <HorizontalBars {...props} /> : <Columns {...props} />;
}

export function lyingDown({ categories, time }: Grid, width: number): boolean {
  // Dates and hours run from left to right, and the axis can leave some of their labels out.
  if (time || (categories.length > 12 && rankOf(categories.map((category) => category.raw)))) {
    return false;
  }
  const band = (width - 40) / Math.max(1, categories.length);
  return categories.some((category) => textWidth(category.label) + 8 > band);
}
