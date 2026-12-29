import { formatShort, formatValue } from "@/charts/format";
import { Legend, legendLayout } from "@/charts/Legend";
import { barPath, DIM, FADE, filtersOf, type GridChartProps, markLabel, RING } from "@/charts/marks";
import { extent, linear } from "@/charts/scales";
import { Stage } from "@/charts/Stage";
import { shorten, textWidth } from "@/charts/text";
import { useAppear } from "@/charts/useAppear";
import { type MarkInfo, useMarks } from "@/charts/useMarks";

const THINNEST = 14;
const THICKEST = 24;
const TALLEST_ROW = 56;
const SCROLLBAR = 14;

/** Bars that lie down, with their names on the left and their values at the end. More rows than
 * fit scroll. */
export function HorizontalBars({ grid, width: full, height, ...options }: GridChartProps) {
  const { categories, series, format } = grid;
  const legend = series.length > 1 ? legendLayout(series, full - SCROLLBAR) : null;
  const top = legend?.height ?? 0;
  const least = series.length * (THINNEST + 2) + 8;
  const row = Math.min(
    Math.max(least, (height - top) / Math.max(1, categories.length)),
    Math.max(TALLEST_ROW, least),
  );
  const tall = Math.ceil(top + row * categories.length);
  const scrolls = tall > height;
  const width = scrolls ? full - SCROLLBAR : full;

  const figures = series.flatMap((line) => line.values.filter((value) => value !== null));
  const [low, high] = extent(figures, true);
  const names = categories.map((category) => shorten(category.label, width * 0.38));
  const valueWidth = (values: number[]) =>
    Math.max(0, ...values.map((value) => textWidth(formatShort(value, format)))) + 8;
  const left = Math.max(...names.map((name) => textWidth(name))) + 14;
  const below = low < 0 ? valueWidth(figures.filter((value) => value < 0)) : 0;
  const x = linear(
    [low, high === low ? low + 1 : high],
    [left + below, width - (high > 0 || low === 0 ? valueWidth(figures.filter((value) => value >= 0)) : 0)],
  );
  const zero = x(0);
  const thick = Math.min(THICKEST, Math.max(THINNEST, (row * 0.72) / series.length - 2));

  const bars = categories.flatMap((category, at) =>
    series.flatMap((line, column) => {
      const value = line.values[at] ?? null;
      if (value === null) {
        return [];
      }
      const y = top + row * (at + 0.5) + (thick + 2) * (column - series.length / 2) + 1;
      const end = x(value);
      const info: MarkInfo = {
        label: markLabel(category, line),
        x: (end + zero) / 2,
        y,
        row: at,
        column,
        filters: filtersOf(category, line),
        tip: {
          title: category.label,
          rows: [{ name: line.name, value: formatValue(value, format), colour: line.colour }],
        },
      };
      return [{ info, value, y, end, at, column, colour: line.colour }];
    }),
  );
  const marks = useMarks(
    bars.map((bar) => bar.info),
    options,
  );
  const appear = useAppear([{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }]);

  return (
    <div className={scrolls ? "h-full overflow-x-hidden overflow-y-auto print:h-auto print:overflow-visible" : undefined}>
      <Stage marks={marks} width={width} height={Math.max(tall, scrolls ? 0 : height)}>
        {legend ? <Legend placed={legend.placed} /> : null}
        {names.map((name, index) => (
          <text
            key={index}
            x={left - 10}
            y={top + row * (index + 0.5)}
            dy="0.35em"
            textAnchor="end"
            className="fill-muted-foreground"
          >
            {name}
          </text>
        ))}
        <g ref={appear}>
          {bars.map((bar, index) => {
            const from = bar.column === 0 ? top + row * bar.at : bar.y - 1;
            const to = bar.column === series.length - 1 ? top + row * (bar.at + 1) : bar.y + thick + 1;
            return (
              <g key={index} {...marks.mark(index)}>
                <rect x={0} y={from} width={width} height={Math.max(0, to - from)} fill="transparent" />
                <path
                  d={barPath(Math.min(bar.end, zero), bar.y, Math.abs(bar.end - zero), thick, bar.value < 0 ? "left" : "right")}
                  fill={bar.colour}
                  opacity={marks.dimmed(index) ? DIM : 1}
                  className={`${FADE} ${RING}`}
                />
                <text
                  x={bar.end + (bar.value < 0 ? -6 : 6)}
                  y={bar.y + thick / 2}
                  dy="0.35em"
                  textAnchor={bar.value < 0 ? "end" : "start"}
                  className="fill-foreground tabular-nums"
                >
                  {formatShort(bar.value, format)}
                </text>
              </g>
            );
          })}
        </g>
        <line x1={zero} x2={zero} y1={top} y2={tall} stroke="var(--border-strong)" />
      </Stage>
    </div>
  );
}
