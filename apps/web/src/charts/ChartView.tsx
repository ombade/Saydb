import { type ReactNode, useMemo } from "react";

import { BarChart } from "@/charts/BarChart";
import { changeFrom } from "@/charts/change";
import { ChartTable } from "@/charts/ChartTable";
import { EmptyChart } from "@/charts/EmptyChart";
import { formatValue } from "@/charts/format";
import { type Grid, gridOf, hasFigures, partsOf } from "@/charts/grid";
import { Heatmap } from "@/charts/Heatmap";
import { figureOf } from "@/charts/highlight";
import { LineChart } from "@/charts/LineChart";
import { READABLE } from "@/charts/marks";
import { changeWords, NumberChart } from "@/charts/NumberChart";
import { PieChart } from "@/charts/PieChart";
import { pointsOf, ScatterChart } from "@/charts/ScatterChart";
import { type Size, useSize } from "@/charts/useSize";
import type { ChartData, Selection, StoredChart } from "@/dashboards/types";

export interface ChartViewProps {
  chart: StoredChart;
  data: ChartData;
  /** For a number: the figure of the period before, if there is one to compare with. */
  before?: number | null;
  /** The value of this chart that is selected; the others are dimmed. */
  selected?: Selection | null;
  /** Called with a clicked value. Only columns the API gave a `column` can be clicked. */
  onSelect?: (selection: Selection) => void;
}

/** Draws one chart to fill its parent. */
export function ChartView(props: ChartViewProps) {
  const [measure, size] = useSize();
  const { chart, data, before } = props;
  const drawing = useMemo(() => drawingOf(chart, data), [chart, data]);
  if (drawing.kind === "table") {
    return <ChartTable {...props} />;
  }
  return (
    <div
      ref={measure}
      role="figure"
      aria-label={`${chart.title}. ${summary(chart, drawing, before)}`}
      className={`h-full w-full min-w-0 text-foreground ${READABLE}`}
    >
      {size ? draw(drawing, props, size) : null}
    </div>
  );
}

type Drawing =
  | { kind: "empty" | "table" }
  | { kind: "number"; value: number }
  | { kind: "scatter"; points: ReturnType<typeof pointsOf> }
  | { kind: "line" | "area" | "bar" | "heatmap"; grid: Grid }
  | { kind: "pie" | "donut"; grid: Grid; parts: NonNullable<ReturnType<typeof partsOf>> };

/** What is drawn, which isn't always what was asked for: a pie can't show a negative figure, and
 * a chart whose columns are missing from the result still has its rows. */
function drawingOf(chart: StoredChart, data: ChartData): Drawing {
  const { kind } = chart;
  if (data.rows.length === 0) {
    return { kind: "empty" };
  }
  if (kind === "table") {
    return { kind };
  }
  if (kind === "number") {
    const value = figureOf(chart, data);
    return value === null ? { kind: data.rows[0]?.some((cell) => cell !== null) ? "table" : "empty" } : { kind, value };
  }
  if (kind === "scatter") {
    const points = pointsOf(chart, data);
    return points.length > 0 ? { kind, points } : { kind: "table" };
  }
  const round = kind === "pie" || kind === "donut";
  const grid = gridOf(round ? { ...chart, series: null } : chart, data, {
    sorted: kind === "line" || kind === "area" || kind === "heatmap",
    ...(kind === "heatmap" ? { most: Infinity } : {}),
  });
  if (!grid) {
    return { kind: "table" };
  }
  if (!hasFigures(grid)) {
    return { kind: "empty" };
  }
  if (round) {
    const parts = partsOf(grid);
    return parts ? { kind, grid, parts } : { kind: "bar", grid };
  }
  return { kind, grid };
}

function draw(drawing: Drawing, { chart, data, before, selected, onSelect }: ChartViewProps, size: Size): ReactNode {
  const shared = { ...size, chartId: chart.id, selected, onSelect };
  switch (drawing.kind) {
    case "number":
      return <NumberChart value={drawing.value} before={before} format={chart.format} {...size} />;
    case "scatter":
      return <ScatterChart chart={chart} data={data} points={drawing.points} {...shared} />;
    case "line":
    case "area":
      return <LineChart key={drawing.kind} grid={drawing.grid} area={drawing.kind === "area"} {...shared} />;
    case "bar":
      return <BarChart grid={drawing.grid} {...shared} />;
    case "heatmap":
      return <Heatmap grid={drawing.grid} {...shared} />;
    case "pie":
    case "donut":
      return (
        <PieChart
          key={drawing.kind}
          grid={drawing.grid}
          parts={drawing.parts}
          donut={drawing.kind === "donut"}
          truncated={data.truncated}
          {...shared}
        />
      );
    default:
      return <EmptyChart />;
  }
}

const NAMES = {
  line: "Line chart",
  area: "Area chart",
  bar: "Bar chart",
  pie: "Pie chart",
  donut: "Donut chart",
  heatmap: "Heat map",
};

/** What a screen reader hears first: the kind, how much there is, and the highest value. */
function summary(chart: StoredChart, drawing: Drawing, before: number | null | undefined): string {
  switch (drawing.kind) {
    case "number": {
      const change = changeFrom(before, drawing.value, chart.format);
      return `${formatValue(drawing.value, chart.format)}${change ? `, ${changeWords(change)}` : ""}`;
    }
    case "scatter":
      return `Scatter chart, ${drawing.points.length} ${drawing.points.length === 1 ? "point" : "points"}`;
    case "empty":
    case "table":
      return "No data for this period";
    default: {
      const { categories, series } = drawing.grid;
      const all = series.flatMap((line) =>
        line.values.flatMap((value, index) =>
          value === null || line.other ? [] : [{ value, at: categories[index]?.label ?? "", name: line.name }],
        ),
      );
      const first = all[0];
      if (!first) {
        return NAMES[drawing.kind];
      }
      const top = all.reduce((best, entry) => (entry.value > best.value ? entry : best), first);
      const where = series.length > 1 ? `${top.at}, ${top.name}` : top.at;
      const across = `${categories.length} ${categories.length === 1 ? "value" : "values"}`;
      const lines = series.length > 1 ? ` in ${series.length} series` : "";
      return `${NAMES[drawing.kind]}, ${across}${lines}. Highest: ${where}, ${formatValue(top.value, chart.format)}`;
    }
  }
}
