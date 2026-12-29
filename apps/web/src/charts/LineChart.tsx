import { axisWidth, BottomAxis, ValueAxis } from "@/charts/Axis";
import { changeFrom } from "@/charts/change";
import { formatShort, formatValue } from "@/charts/format";
import type { Grid, Series } from "@/charts/grid";
import { Legend, legendLayout } from "@/charts/Legend";
import { DIM, FADE, type GridChartProps } from "@/charts/marks";
import { extent, linear, niceTicks, type Scale, type Tick, timeTicks } from "@/charts/scales";
import { Stage } from "@/charts/Stage";
import { shorten, textWidth } from "@/charts/text";
import { useAppear } from "@/charts/useAppear";
import { type MarkInfo, useMarks } from "@/charts/useMarks";

const BOTTOM = 24;
const TOP = 8;
const ROOMY = 420;

/** Lines, or areas with a light wash under them. Areas lie over each other, not on top of each
 * other, so every line can be read against the axis. */
export function LineChart({ grid, width, height, area, ...options }: GridChartProps & { area: boolean }) {
  const { categories, series, format } = grid;
  const layout = layoutOf(grid, width, height, area);
  const { xs, y, left, right, top, bottom, ticks, ends, legend } = layout;
  const single = series.length === 1 ? series[0] : undefined;

  const infos = categories.map((category, index): MarkInfo => {
    const heights = series.flatMap((line) => {
      const value = line.values[index] ?? null;
      return value === null ? [] : [y(value)];
    });
    const value = single?.values[index] ?? null;
    const change = value === null ? null : changeFrom(single?.values[index - 1], value, format);
    const before = categories[index - 1]?.label.replace(/^Week/, "week") ?? "";
    return {
      label: category.label,
      x: xs[index] ?? 0,
      y: heights.length > 0 ? Math.min(...heights) : (top + bottom) / 2,
      row: 0,
      column: index,
      filters: category.filter ? [category.filter] : null,
      tip: {
        title: category.label,
        rows: series.map((line) => {
          const figure = line.values[index] ?? null;
          return {
            name: line.name,
            value: figure === null ? "No data" : formatValue(figure, format),
            colour: line.colour,
            ...(single && change && change.direction !== "same"
              ? { note: `${change.direction} ${change.amount} from ${before}` }
              : {}),
          };
        }),
      },
    };
  });
  const marks = useMarks(infos, options);
  const appear = useAppear([{ clipPath: "inset(-8px 100% -8px 0)" }, { clipPath: "inset(-8px 0 -8px 0)" }], 500);
  const faded = marks.chosen.size > 0 ? DIM : 1;

  return (
    <Stage marks={marks} width={width} height={height}>
      {legend ? <Legend placed={legend.placed} mark="line" /> : null}
      <ValueAxis ticks={ticks} scale={y} left={left} right={right} format={format} />
      <BottomAxis ticks={bottomTicks(grid, xs, right - left)} y={bottom} left={0} right={width} />
      <g ref={appear}>
        {series.map((line, index) => (
          <Line key={index} line={line} xs={xs} y={y} base={y(Math.max(0, ticks[0] ?? 0))} area={area} faded={faded} />
        ))}
      </g>
      {ends.map((end, index) => (
        <text key={index} x={right + 8} y={end.y} dy="0.35em" className="fill-foreground">
          {end.text}
        </text>
      ))}
      {categories.map((_, index) => {
        const x = xs[index] ?? 0;
        const from = index === 0 ? left - 8 : (x + (xs[index - 1] ?? x)) / 2;
        const to = index === categories.length - 1 ? right + 8 : (x + (xs[index + 1] ?? x)) / 2;
        const lit = marks.active === index || marks.chosen.has(index);
        return (
          <g key={index} {...marks.mark(index)}>
            <rect x={from} y={top} width={Math.max(0, to - from)} height={bottom - top} fill="transparent" />
            {lit ? <line x1={x} x2={x} y1={top} y2={bottom} stroke="var(--muted-foreground)" /> : null}
            {series.map((line, number) => {
              const value = line.values[index] ?? null;
              return lit && value !== null ? <Dot key={number} x={x} y={y(value)} colour={line.colour} /> : null;
            })}
          </g>
        );
      })}
    </Stage>
  );
}

function Dot({ x, y, colour }: { x: number; y: number; colour: string }) {
  return <circle cx={x} cy={y} r={4.5} fill={colour} stroke="var(--card)" strokeWidth={2} />;
}

function Line({
  line,
  xs,
  y,
  base,
  area,
  faded,
}: {
  line: Series;
  xs: number[];
  y: Scale;
  base: number;
  area: boolean;
  faded: number;
}) {
  const runs = runsOf(line.values).map((run) =>
    run.map(({ index, value }) => ({ x: xs[index] ?? 0, y: y(value) })),
  );
  const paths = runs.map((run) => `M${run.map((point) => `${point.x} ${point.y}`).join("L")}`);
  const last = runs.at(-1)?.at(-1);
  return (
    <g opacity={faded} className={FADE}>
      {area
        ? runs.map((run, index) => (
            <path
              key={index}
              d={`${paths[index] ?? ""}L${run.at(-1)?.x ?? 0} ${base}L${run[0]?.x ?? 0} ${base}z`}
              fill={line.colour}
              fillOpacity={0.12}
            />
          ))
        : null}
      <path
        d={paths.join("")}
        fill="none"
        stroke={line.colour}
        strokeWidth={2}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      {runs.map(([only, more], index) =>
        // A point between two gaps has no line to show it.
        only && !more ? <Dot key={index} x={only.x} y={only.y} colour={line.colour} /> : null,
      )}
      {last ? <Dot x={last.x} y={last.y} colour={line.colour} /> : null}
    </g>
  );
}

/** The stretches without a null, so a gap in the data is a gap in the line. */
export function runsOf(values: (number | null)[]): { index: number; value: number }[][] {
  const runs: { index: number; value: number }[][] = [];
  let run: { index: number; value: number }[] = [];
  values.forEach((value, index) => {
    if (value === null) {
      run = [];
      return;
    }
    if (run.length === 0) {
      runs.push(run);
    }
    run.push({ index, value });
  });
  return runs;
}

function bottomTicks(grid: Grid, xs: number[], width: number): Tick[] {
  const { categories, time, unit } = grid;
  if (!time) {
    const widest = Math.max(...categories.map((category) => textWidth(category.label)));
    const stride = Math.ceil(categories.length / Math.max(1, Math.floor(width / (widest + 12))));
    return categories.flatMap((category, index) =>
      index % stride === 0 ? [{ at: xs[index] ?? 0, label: shorten(category.label, 120) }] : [],
    );
  }
  const days = categories.map((category) => category.day ?? 0);
  const x = linear([days[0] ?? 0, days.at(-1) ?? 0], [xs[0] ?? 0, xs.at(-1) ?? 0]);
  const wide = unit === "year" ? 44 : unit === "month" || unit === "quarter" ? 62 : 76;
  return timeTicks(days, unit, Math.max(2, Math.floor(width / wide))).map(({ at, label }) => ({
    at: x(at),
    label,
  }));
}

function layoutOf({ categories, series, format, time }: Grid, width: number, height: number, area: boolean) {
  const figures = series.flatMap((line) => line.values.filter((value) => value !== null));
  const [low, high] = extent(figures, area);
  const ticks = niceTicks(low, high, Math.max(2, Math.round(height / 60)), figures.every(Number.isInteger));
  const left = axisWidth(ticks, format);
  const bottom = height - BOTTOM;
  const scale = (top: number) => linear([ticks[0] ?? 0, ticks.at(-1) ?? 1], [bottom, top]);

  // The names go at the ends of the lines when they have room there, and need no legend then.
  const ends = series.map((line) => {
    const value = line.values.at(-1) ?? null;
    return value === null
      ? null
      : { y: scale(TOP)(value), text: series.length === 1 ? formatShort(value, format) : shorten(line.name, 130) };
  });
  const placed = ends.filter((end) => end !== null);
  const heights = placed.map((end) => end.y).sort((a, b) => a - b);
  const apart = heights.every((at, index) => index === 0 || at - (heights[index - 1] ?? 0) >= 15);
  const named = width >= ROOMY && categories.length > 1 && series.length <= 4 && placed.length === series.length && apart;
  const legend = series.length > 1 && !named ? legendLayout(series, width) : null;

  const top = TOP + (legend?.height ?? 0);
  const right = width - (named ? Math.max(...placed.map((end) => textWidth(end.text))) + 10 : 10);
  const at = categories.map((category, index) => (time ? (category.day ?? 0) : index));
  const x = linear([at[0] ?? 0, at.at(-1) ?? 0], [left + 6, right - 6]);
  return { xs: at.map(x), y: scale(top), left, right, top, bottom, ticks, ends: named ? placed : [], legend };
}
