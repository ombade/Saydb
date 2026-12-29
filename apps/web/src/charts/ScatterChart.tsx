import { axisWidth, BottomAxis, ValueAxis } from "@/charts/Axis";
import { filterFor } from "@/charts/filters";
import { columnLabel, formatShort, formatValue, labelOf, toNumber } from "@/charts/format";
import { colourOf, columnIndex, firstColour } from "@/charts/grid";
import { Legend, legendLayout, pointShape } from "@/charts/Legend";
import { DIM, FADE, RING } from "@/charts/marks";
import { extent, linear, niceTicks } from "@/charts/scales";
import { Stage } from "@/charts/Stage";
import { useAppear } from "@/charts/useAppear";
import { type MarkInfo, type MarksOptions, useMarks } from "@/charts/useMarks";
import type { ChartData, StoredChart } from "@/dashboards/types";

const MOST_COLOURS = 3;
const RADIUS = 4.5;
const REACH = 32;

export interface Point {
  x: number;
  y: number;
  /** What the point stands for, from a column the chart doesn't draw, such as the film. */
  name: string | null;
  series: string | null;
  row: unknown[];
}

export function pointsOf(chart: StoredChart, data: ChartData): Point[] {
  const [x, y, by] = [chart.x, chart.y[0], chart.series].map((name) => columnIndex(data, name));
  if (x === undefined || y === undefined || by === undefined) {
    return [];
  }
  const named = data.columns.findIndex(
    (_, index) =>
      ![x, y, by].includes(index) &&
      data.rows.some((row) => typeof row[index] === "string" && toNumber(row[index]) === null),
  );
  return data.rows
    .flatMap((row) => {
      const [across, up] = [toNumber(row[x]), toNumber(row[y])];
      return across === null || up === null
        ? []
        : [
            {
              x: across,
              y: up,
              name: named === -1 ? null : labelOf(row[named], null),
              series: by === -1 ? null : labelOf(row[by], data.columns[by]?.unit ?? null),
              row,
            },
          ];
    })
    .sort((a, b) => a.x - b.x || a.y - b.y);
}

interface ScatterProps extends Omit<MarksOptions, "nearest"> {
  chart: StoredChart;
  data: ChartData;
  points: Point[];
  width: number;
  height: number;
}

export function ScatterChart({ chart, data, points, width, height, ...options }: ScatterProps) {
  const names = [...new Set(points.map((point) => point.series))].filter((name) => name !== null);
  const coloured = names.length > 1 && names.length <= MOST_COLOURS;
  const keys = names.map((name, index) => ({ name, colour: colourOf(index, firstColour(chart)) }));
  const legend = coloured ? legendLayout(keys, width) : null;
  const [xName, yName] = [columnLabel(chart.x ?? ""), columnLabel(chart.y[0] ?? "")];

  // The names of both axes: a scatter can't be read without them.
  const top = (legend?.height ?? 0) + 24;
  const bottom = height - 42;
  const [xs, ys] = [points.map((point) => point.x), points.map((point) => point.y)];
  const yTicks = niceTicks(...extent(ys, false), Math.max(2, Math.round(height / 60)), ys.every(Number.isInteger));
  const left = axisWidth(yTicks, chart.format);
  const xTicks = niceTicks(...extent(xs, false), Math.max(2, Math.round(width / 90)), xs.every(Number.isInteger));
  const x = linear([xTicks[0] ?? 0, xTicks.at(-1) ?? 1], [left + 6, width - 10]);
  const y = linear([yTicks[0] ?? 0, yTicks.at(-1) ?? 1], [bottom, top]);
  // x has no format of its own; the chart's belongs to y.
  const xText = (value: number) => (/(^|_)year$/i.test(chart.x ?? "") ? String(value) : formatValue(value, "number"));

  const drawn = points.map((point, index) => {
    const at = names.indexOf(point.series ?? "");
    const filters = [chart.x, chart.series]
      .map((name) => columnIndex(data, name))
      .map((column) => filterFor(data.columns[column], point.row[column]))
      .filter((filter) => filter !== null);
    const xFilter = filterFor(data.columns[columnIndex(data, chart.x)], point.x);
    const info: MarkInfo = {
      label: [xFilter ? xText(point.x) : null, point.series].filter(Boolean).join(", ") || xText(point.x),
      x: x(point.x),
      y: y(point.y),
      row: 0,
      column: index,
      filters: filters.length > 0 ? filters : null,
      tip: {
        title: [point.name, point.series].filter(Boolean).join(", ") || "Point",
        rows: [
          { name: yName, value: formatValue(point.y, chart.format) },
          { name: xName, value: xText(point.x) },
        ],
      },
    };
    return { info, shape: coloured ? at : 0 };
  });
  const marks = useMarks(
    drawn.map((point) => point.info),
    {
      ...options,
      nearest: (px, py) => {
        let best: number | null = null;
        let distance = REACH;
        drawn.forEach(({ info }, index) => {
          const away = Math.hypot(info.x - px, info.y - py);
          if (away < distance) {
            best = index;
            distance = away;
          }
        });
        return best;
      },
    },
  );
  const appear = useAppear([{ opacity: 0 }, { opacity: 1 }], 350);

  return (
    <Stage marks={marks} width={width} height={height}>
      {legend ? <Legend placed={legend.placed} mark="point" /> : null}
      <rect width={width} height={height} fill="transparent" />
      <text x={0} y={top - 12} className="fill-muted-foreground">
        {yName}
      </text>
      <text x={width} y={height - 4} textAnchor="end" className="fill-muted-foreground">
        {xName}
      </text>
      <ValueAxis ticks={yTicks} scale={y} left={left} right={width} format={chart.format} />
      <BottomAxis
        ticks={xTicks.map((tick) => ({
          at: x(tick),
          label: /(^|_)year$/i.test(chart.x ?? "") ? String(tick) : formatShort(tick, "number"),
        }))}
        y={bottom}
        left={0}
        right={width}
      />
      <g ref={appear}>
        {drawn.map(({ info, shape }, index) => (
          <g key={index} {...marks.mark(index)}>
            <path
              d={pointShape(shape, info.x, info.y, marks.active === index ? RADIUS + 1.5 : RADIUS)}
              fill={colourOf(shape, firstColour(chart))}
              fillOpacity={0.8}
              stroke="var(--card)"
              strokeWidth={1}
              opacity={marks.dimmed(index) ? DIM : 1}
              className={`${FADE} ${RING}`}
            />
          </g>
        ))}
      </g>
    </Stage>
  );
}
