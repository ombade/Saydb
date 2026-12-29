import { axisWidth, BottomAxis, ValueAxis } from "@/charts/Axis";
import { dayOf, formatShort, formatTick, formatValue } from "@/charts/format";
import type { Grid } from "@/charts/grid";
import { Legend, legendLayout } from "@/charts/Legend";
import { barPath, DIM, FADE, filtersOf, type GridChartProps, markLabel, RING } from "@/charts/marks";
import { extent, linear, niceTicks, type Tick } from "@/charts/scales";
import { Stage } from "@/charts/Stage";
import { textWidth } from "@/charts/text";
import { useAppear } from "@/charts/useAppear";
import { type MarkInfo, useMarks } from "@/charts/useMarks";

const BOTTOM = 24;
const THICKEST = 24;
const LABEL = 16;

export function Columns({ grid, width, height, ...options }: GridChartProps) {
  const { categories, series, format } = grid;
  const legend = series.length > 1 ? legendLayout(series, width) : null;
  const top = 8 + (legend?.height ?? 0);
  const bottom = height - BOTTOM;
  const figures = series.flatMap((line) => line.values.filter((value) => value !== null));
  const [low, high] = extent(figures, true);
  const ticks = niceTicks(low, high, Math.max(2, Math.round(height / 60)), figures.every(Number.isInteger));

  // With a number on every column the axis would say everything twice.
  const share = width / Math.max(1, categories.length) / series.length;
  const slot = series.length === 1 ? share : Math.min(THICKEST + 2, share * 0.78);
  const labelled = figures.every((value) => textWidth(formatShort(value, format)) + 4 <= slot);
  const left = labelled ? 0 : axisWidth(ticks, format);
  const range: [number, number] = labelled
    ? [low, high === low ? low + 1 : high]
    : [ticks[0] ?? 0, ticks.at(-1) ?? 1];
  const y = linear(range, [
    bottom - (labelled && low < 0 ? LABEL : 0),
    top + (labelled && high > 0 ? LABEL : 0),
  ]);
  const zero = y(0);

  const band = (width - left) / Math.max(1, categories.length);
  const gap = band / series.length > 6 ? 2 : 0;
  // Very thin columns touch: gaps under a pixel would only shimmer.
  const thick = gap ? Math.min(THICKEST, (band * 0.78) / series.length - gap) : band / series.length;
  const step = thick + gap;

  const bars = categories.flatMap((category, column) =>
    series.flatMap((line, row) => {
      const value = line.values[column] ?? null;
      if (value === null) {
        return [];
      }
      const x = left + band * (column + 0.5) + step * (row - series.length / 2) + gap / 2;
      const end = y(value);
      const info: MarkInfo = {
        label: markLabel(category, line),
        x: x + thick / 2,
        y: Math.min(end, zero) - (labelled ? LABEL - 6 : 0),
        row,
        column,
        filters: filtersOf(category, line),
        tip: {
          title: category.label,
          rows: [{ name: line.name, value: formatValue(value, format), colour: line.colour }],
        },
      };
      return [{ info, value, x, end, colour: line.colour, row, column }];
    }),
  );
  const marks = useMarks(
    bars.map((bar) => bar.info),
    options,
  );
  const appear = useAppear([{ clipPath: "inset(100% 0 0 0)" }, { clipPath: "inset(0 0 0 0)" }]);

  return (
    <Stage marks={marks} width={width} height={height}>
      {legend ? <Legend placed={legend.placed} /> : null}
      {labelled ? null : <ValueAxis ticks={ticks} scale={y} left={left} right={width} format={format} />}
      <BottomAxis ticks={ticksOf(grid, left, band)} y={bottom} left={0} right={width} />
      <g ref={appear}>
        {bars.map((bar, index) => {
          const first = bar.row === 0 ? left + band * bar.column : bar.x - gap / 2;
          const last = bar.row === series.length - 1 ? left + band * (bar.column + 1) : bar.x + thick + gap / 2;
          return (
            <g key={index} {...marks.mark(index)}>
              <rect x={first} y={top} width={Math.max(0, last - first)} height={bottom - top} fill="transparent" />
              <path
                d={barPath(bar.x, Math.min(bar.end, zero), thick, Math.abs(bar.end - zero), bar.value < 0 ? "bottom" : "top")}
                fill={bar.colour}
                shapeRendering={gap ? undefined : "crispEdges"}
                opacity={marks.dimmed(index) ? DIM : 1}
                className={`${FADE} ${RING}`}
              />
              {labelled ? (
                <text
                  x={bar.x + thick / 2}
                  y={bar.value < 0 ? bar.end + 13 : bar.end - 5}
                  textAnchor="middle"
                  className="fill-foreground"
                >
                  {formatShort(bar.value, format)}
                </text>
              ) : null}
            </g>
          );
        })}
      </g>
      <line x1={left} x2={width} y1={zero} y2={zero} stroke="var(--border-strong)" />
    </Stage>
  );
}

/** Every label, or every second, third and so on where they don't all fit. */
function ticksOf({ categories, time, unit }: Grid, left: number, band: number): Tick[] {
  const widest = time ? (unit === "month" || unit === "quarter" || unit === "year" ? 58 : 78) : Math.max(0, ...categories.map((category) => textWidth(category.label)));
  const stride = Math.max(1, Math.ceil((widest + 6) / band));
  const shown = categories
    .map((category, index) => ({ category, at: left + band * (index + 0.5) }))
    .filter((_, index) => index % stride === 0);
  return shown.map(({ category, at }, index) => {
    if (category.day === null || !time) {
      return { at, label: category.label };
    }
    const before = shown[index - 1]?.category.day ?? null;
    return { at, label: formatTick(dayOf(category.day), unit, before === null ? null : dayOf(before)) };
  });
}
