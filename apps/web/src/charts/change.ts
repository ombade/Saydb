import type { Format } from "@/charts/format";

export interface Change {
  direction: "up" | "down" | "same";
  /** Without a sign: "12%", or "2.3 points" between two percentages. */
  amount: string;
}

const rounded = (value: number) =>
  new Intl.NumberFormat("en", { maximumFractionDigits: value >= 10 ? 0 : 1 }).format(value);

/** How far a figure moved, or null when a percentage would mean nothing (from zero or less).
 * Between two percentages it counts points: 10% to 12% is 2 points, and "20%" would mislead. */
export function changeFrom(
  before: number | null | undefined,
  now: number,
  format: Format,
): Change | null {
  if (before === null || before === undefined || !Number.isFinite(before) || before <= 0) {
    return null;
  }
  const points = format === "percent";
  const moved = points ? now - before : ((now - before) / before) * 100;
  const size = rounded(Math.abs(moved));
  if (size === "0") {
    return { direction: "same", amount: points ? "0 points" : "0%" };
  }
  const amount = points ? `${size} ${size === "1" ? "point" : "points"}` : `${size}%`;
  return { direction: moved > 0 ? "up" : "down", amount };
}
