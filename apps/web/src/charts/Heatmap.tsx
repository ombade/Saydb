import { useId } from "react";

import { BottomAxis } from "@/charts/Axis";
import { dayOf, formatShort, formatTick, formatValue } from "@/charts/format";
import { DIM, FADE, filtersOf, type GridChartProps, markLabel, RING } from "@/charts/marks";
import { rankOf } from "@/charts/order";
import { extent } from "@/charts/scales";
import { Stage } from "@/charts/Stage";
import { shorten, textWidth } from "@/charts/text";
import { useAppear } from "@/charts/useAppear";
import { type MarkInfo, useMarks } from "@/charts/useMarks";
import { cn } from "@/lib/utils";

const HEAD = 20;
const BOTTOM = 22;
const LOWEST_ROW = 14;
const SCALE = 80;

const colourAt = (part: number) =>
  `color-mix(in oklab, var(--chart-high) ${(part * 100).toFixed(1)}%, var(--chart-low))`;

/** Black or white, whichever has more contrast on the cell. Worked out from --chart-low and
 * --chart-high in index.css: the two swap places in the dark theme, at these points. */
const inkAt = (part: number) =>
  cn(
    part < 0.64 ? "fill-black print:fill-black" : "fill-white print:fill-white",
    part < 0.57 ? "dark:fill-white" : "dark:fill-black",
  );

export function Heatmap({ grid, width: full, height, ...options }: GridChartProps) {
  const id = useId();
  const { categories, format } = grid;
  const rank = rankOf(grid.series.map((line) => line.raw));
  const series = rank ? [...grid.series].sort((a, b) => rank(a.raw) - rank(b.raw)) : grid.series;
  const row = Math.max(LOWEST_ROW, (height - HEAD - BOTTOM) / Math.max(1, series.length));
  const bottom = HEAD + row * series.length;
  const scrolls = bottom + BOTTOM > height + 1;
  const width = scrolls ? full - 14 : full;
  const names = series.map((line) => shorten(line.name, width * 0.3));
  const left = Math.max(...names.map((name) => textWidth(name))) + 14;
  const band = (width - left) / Math.max(1, categories.length);
  const gap = band > 8 ? 2 : band > 4 ? 1 : 0;

  const figures = series.flatMap((line) => line.values.filter((value) => value !== null));
  const [low, high] = extent(figures, false);
  const part = (value: number) => (high === low ? 1 : (value - low) / (high - low));
  const written =
    row >= 16 && figures.every((value) => textWidth(formatShort(value, format)) + 6 <= band - gap);

  const cells = series.flatMap((line, down) =>
    categories.map((category, across) => {
      const value = line.values[across] ?? null;
      const info: MarkInfo = {
        label: markLabel(category, line),
        x: left + band * (across + 0.5),
        y: HEAD + row * down,
        row: down,
        column: across,
        filters: value === null ? null : filtersOf(category, line),
        tip: {
          title: `${category.label}, ${line.name}`,
          rows: [
            value === null
              ? { name: "", value: "No data" }
              : { name: "", value: formatValue(value, format), colour: colourAt(part(value)) },
          ],
        },
      };
      return { info, value };
    }),
  );
  const marks = useMarks(
    cells.map((cell) => cell.info),
    options,
  );
  const appear = useAppear([{ opacity: 0 }, { opacity: 1 }], 350);
  const [from, to] = [formatShort(low, format), formatShort(high, format)];
  const scaleX = width - textWidth(to) - 6 - SCALE;

  return (
    <div className={scrolls ? "h-full overflow-x-hidden overflow-y-auto print:h-auto print:overflow-visible" : undefined}>
      <Stage marks={marks} width={width} height={scrolls ? bottom + BOTTOM : height}>
        <defs>
          <linearGradient id={id}>
            {[0, 0.25, 0.5, 0.75, 1].map((at) => (
              <stop key={at} offset={at} stopColor={colourAt(at)} />
            ))}
          </linearGradient>
        </defs>
        <g className="fill-muted-foreground">
          <text x={scaleX - 6} y={12} textAnchor="end">
            {from}
          </text>
          <rect x={scaleX} y={3} width={SCALE} height={10} rx={2.5} fill={`url(#${id})`} />
          <text x={width} y={12} textAnchor="end">
            {to}
          </text>
        </g>
        {names.map((name, index) => (
          <text
            key={index}
            x={left - 10}
            y={HEAD + row * (index + 0.5)}
            dy="0.35em"
            textAnchor="end"
            className="fill-muted-foreground"
          >
            {name}
          </text>
        ))}
        <g ref={appear}>
          {cells.map(({ info, value }, index) => (
            <g key={index} {...marks.mark(index)}>
              <rect
                x={left + band * info.column}
                y={HEAD + row * info.row}
                width={band}
                height={row}
                fill="transparent"
              />
              <rect
                x={left + band * info.column + gap / 2}
                y={HEAD + row * info.row + gap / 2}
                width={band - gap}
                height={row - gap}
                rx={Math.min(3, band / 5)}
                fill={value === null ? "var(--muted)" : colourAt(part(value))}
                stroke={marks.active === index ? "var(--foreground)" : "none"}
                opacity={marks.dimmed(index) && marks.chosen.size > 0 ? DIM : 1}
                className={`${FADE} ${RING}`}
              />
              {written && value !== null ? (
                <text
                  x={left + band * (info.column + 0.5)}
                  y={HEAD + row * (info.row + 0.5)}
                  dy="0.35em"
                  textAnchor="middle"
                  className={
                    marks.dimmed(index) && marks.chosen.size > 0 ? "fill-foreground" : inkAt(part(value))
                  }
                >
                  {formatShort(value, format)}
                </text>
              ) : null}
            </g>
          ))}
        </g>
        <BottomAxis
          ticks={acrossTicks(categories.map((category) => category.label), left, band, (index) => {
            const day = categories[index]?.day;
            return day === null || day === undefined || !grid.time ? null : dayOf(day);
          }, grid.unit)}
          y={bottom}
          left={0}
          right={width}
        />
      </Stage>
    </div>
  );
}

function acrossTicks(
  labels: string[],
  left: number,
  band: number,
  day: (index: number) => Date | null,
  unit: Parameters<typeof formatTick>[1],
) {
  const time = day(0) !== null;
  const widest = time ? 58 : Math.min(90, Math.max(0, ...labels.map((label) => textWidth(label))));
  // Names are cut short to stay under their cell; dates and numbers skip some instead.
  const names = !time && rankOf(labels) === null;
  const stride = names && band >= 34 ? 1 : Math.max(1, Math.ceil((widest + 6) / band));
  return labels.flatMap((label, index) => {
    if (index % stride !== 0) {
      return [];
    }
    const date = day(index);
    const text = date ? formatTick(date, unit, day(index - stride)) : shorten(label, Math.max(30, band * stride - 4));
    return [{ at: left + band * (index + 0.5), label: text }];
  });
}
