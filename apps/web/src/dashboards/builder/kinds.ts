import {
  ChartArea,
  ChartColumn,
  ChartLine,
  ChartPie,
  ChartScatter,
  CircleDot,
  Grid3x3,
  Hash,
  type LucideIcon,
  Table2,
} from "lucide-react";

import type { ChartKind } from "@/dashboards/types";

/** How each kind of chart is called and drawn in lists. */
export const KINDS: Record<ChartKind, { name: string; article: "a" | "an"; Icon: LucideIcon }> = {
  number: { name: "number card", article: "a", Icon: Hash },
  line: { name: "line chart", article: "a", Icon: ChartLine },
  area: { name: "area chart", article: "an", Icon: ChartArea },
  bar: { name: "bar chart", article: "a", Icon: ChartColumn },
  pie: { name: "pie chart", article: "a", Icon: ChartPie },
  donut: { name: "donut chart", article: "a", Icon: CircleDot },
  heatmap: { name: "heat map", article: "a", Icon: Grid3x3 },
  scatter: { name: "scatter plot", article: "a", Icon: ChartScatter },
  table: { name: "table", article: "a", Icon: Table2 },
};
