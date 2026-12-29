import { formatShare, formatShort, formatValue } from "@/charts/format";
import type { Part } from "@/charts/grid";
import { DIM, FADE, type GridChartProps, RING } from "@/charts/marks";
import { Stage } from "@/charts/Stage";
import { shorten, textWidth } from "@/charts/text";
import { useAppear } from "@/charts/useAppear";
import { type MarkInfo, useMarks } from "@/charts/useMarks";

const ROW = 22;
const SWATCH = 18;

interface PieProps extends GridChartProps {
  parts: Part[];
  donut: boolean;
  /** Rows are missing, so the total is not the total. */
  truncated: boolean;
}

/** Slices with a list of their names, values and shares, which is also part of each mark: a thin
 * slice is hard to hit, its row isn't. */
export function PieChart({ grid, parts, donut, truncated, width, height, ...options }: PieProps) {
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  const whole = grid.adds && !truncated;
  const layout = layoutOf(parts, width, height);
  const { radius, cx, cy, list } = layout;
  const hole = donut ? radius * 0.64 : 0;
  const figures = parts.map((part) =>
    whole ? formatShare(part.value / total) : formatShort(part.value, grid.format),
  );
  const figureWidth = Math.max(...figures.map((figure) => textWidth(figure)));

  const slices = parts.map((part, index) => {
    const start = parts.slice(0, index).reduce((sum, earlier) => sum + earlier.value, 0) / total;
    const end = start + part.value / total;
    const middle = (start + end) * Math.PI - Math.PI / 2;
    const reach = (radius + hole) / 2;
    const info: MarkInfo = {
      label: part.name,
      x: cx + Math.cos(middle) * reach,
      y: cy + Math.sin(middle) * reach,
      row: index,
      column: 0,
      filters: part.filter ? [part.filter] : null,
      tip: {
        title: part.name,
        rows: [
          {
            name: grid.series[0]?.name ?? "",
            value: formatValue(part.value, grid.format),
            colour: part.colour,
            ...(whole ? { note: `${formatShare(part.value / total)} of the total` } : {}),
          },
        ],
      },
    };
    return { info, part, path: slicePath(cx, cy, radius, hole, start, end) };
  });
  const marks = useMarks(
    slices.map((slice) => slice.info),
    options,
  );
  const appear = useAppear([{ opacity: 0, clipPath: "circle(0%)" }, { opacity: 1, clipPath: "circle(75%)" }]);

  return (
    <Stage marks={marks} width={width} height={height}>
      <g ref={appear}>
        {slices.map(({ part, path }, index) => {
          const y = list.y + index * ROW;
          return (
            <g key={index} {...marks.mark(index)}>
              <path
                d={path}
                fillRule="evenodd"
                fill={part.colour}
                stroke="var(--card)"
                strokeWidth={2}
                strokeLinejoin="round"
                opacity={marks.dimmed(index) ? DIM : 1}
                className={`${FADE} ${RING}`}
              />
              <rect
                x={list.x - 4}
                y={y}
                width={list.width + 8}
                height={ROW}
                rx={4}
                className={marks.active === index ? "fill-muted" : "fill-transparent"}
              />
              <rect x={list.x} y={y + 6} width={10} height={10} rx={2.5} fill={part.colour} />
              <text x={list.x + SWATCH} y={y + ROW / 2} dy="0.35em" className="fill-muted-foreground">
                {shorten(part.name, list.width - SWATCH - figureWidth - 10)}
              </text>
              <text
                x={list.x + list.width}
                y={y + ROW / 2}
                dy="0.35em"
                textAnchor="end"
                className="fill-foreground tabular-nums"
              >
                {figures[index]}
              </text>
            </g>
          );
        })}
      </g>
      {donut && whole && hole >= 30 ? (
        <g textAnchor="middle" aria-hidden className="pointer-events-none">
          <text
            x={cx}
            y={cy}
            dy="0.1em"
            fontSize={Math.min(26, (hole * 1.5) / textWidth(formatShort(total, grid.format), 1))}
            className="fill-foreground font-semibold"
          >
            {formatShort(total, grid.format)}
          </text>
          <text x={cx} y={cy + 18} className="fill-muted-foreground">
            Total
          </text>
        </g>
      ) : null}
    </Stage>
  );
}

/** The list beside the circle, or under it in a tall and narrow card. */
function layoutOf(parts: Part[], width: number, height: number) {
  const rows = parts.length * ROW;
  const names = Math.max(...parts.map((part) => textWidth(part.name))) + SWATCH + 70;
  if (height > width * 0.9 && height - rows - 12 >= 120) {
    const size = Math.min(width, height - rows - 12, 360);
    const listWidth = Math.min(width - 8, Math.max(200, names));
    return {
      radius: size / 2 - 4,
      cx: width / 2,
      cy: size / 2,
      list: { x: (width - listWidth) / 2, y: size + 12, width: listWidth },
    };
  }
  const size = Math.min(height, width * 0.46, 360);
  const listWidth = Math.min(width - size - 24, names, 300);
  const x = Math.max(0, (width - size - 24 - listWidth) / 2);
  return {
    radius: size / 2 - 4,
    cx: x + size / 2,
    cy: height / 2,
    list: { x: x + size + 20, y: Math.max(0, (height - rows) / 2), width: listWidth },
  };
}

/** `start` and `end` are parts of a full turn, from the top. */
export function slicePath(cx: number, cy: number, outer: number, inner: number, start: number, end: number): string {
  if (end - start <= 0) {
    return "";
  }
  if (end - start >= 0.9999) {
    // An arc can't end where it began, so a full circle takes two.
    const ring = (r: number) => `M${cx - r} ${cy}a${r} ${r} 0 1 1 ${2 * r} 0a${r} ${r} 0 1 1 ${-2 * r} 0z`;
    return ring(outer) + (inner > 0 ? ring(inner) : "");
  }
  const at = (turn: number, r: number) => {
    const angle = turn * 2 * Math.PI - Math.PI / 2;
    return `${(cx + r * Math.cos(angle)).toFixed(2)} ${(cy + r * Math.sin(angle)).toFixed(2)}`;
  };
  const large = end - start > 0.5 ? 1 : 0;
  const back = inner > 0 ? `L${at(end, inner)}A${inner} ${inner} 0 ${large} 0 ${at(start, inner)}` : `L${cx} ${cy}`;
  return `M${at(start, outer)}A${outer} ${outer} 0 ${large} 1 ${at(end, outer)}${back}z`;
}
