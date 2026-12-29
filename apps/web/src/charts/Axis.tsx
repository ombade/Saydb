import { type Format, formatShort } from "@/charts/format";
import type { Scale, Tick } from "@/charts/scales";
import { textWidth } from "@/charts/text";

export function axisWidth(ticks: number[], format: Format): number {
  return Math.ceil(Math.max(0, ...ticks.map((tick) => textWidth(formatShort(tick, format)))) + 8);
}

/** Hairlines with their values on the left; the one at zero is a little stronger. */
export function ValueAxis({
  ticks,
  scale,
  left,
  right,
  format,
}: {
  ticks: number[];
  scale: Scale;
  left: number;
  right: number;
  format: Format;
}) {
  return (
    <g aria-hidden>
      {ticks.map((tick) => (
        <g key={tick}>
          <line
            x1={left}
            x2={right}
            y1={scale(tick)}
            y2={scale(tick)}
            stroke={tick === 0 ? "var(--border-strong)" : "var(--border)"}
          />
          <text
            x={left - 8}
            y={scale(tick)}
            dy="0.35em"
            textAnchor="end"
            className="fill-muted-foreground tabular-nums"
          >
            {formatShort(tick, format)}
          </text>
        </g>
      ))}
    </g>
  );
}

/** Labels under the plot. One that would touch the label before it is left out. */
export function BottomAxis({
  ticks,
  y,
  left,
  right,
}: {
  ticks: Tick[];
  y: number;
  left: number;
  right: number;
}) {
  const shown: { x: number; label: string }[] = [];
  let end = -Infinity;
  for (const { at, label } of ticks) {
    const half = textWidth(label) / 2;
    const x = Math.max(left + half, Math.min(right - half, at));
    if (x - half >= end + 8) {
      shown.push({ x, label });
      end = x + half;
    }
  }
  return (
    <g aria-hidden>
      {shown.map(({ x, label }) => (
        <text key={x} x={x} y={y + 16} textAnchor="middle" className="fill-muted-foreground">
          {label}
        </text>
      ))}
    </g>
  );
}
