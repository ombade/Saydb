import { dayNumber, dayOf, formatTick, type Unit } from "@/charts/format";
import { isoDay } from "@/dashboards/period";

export type Scale = (value: number) => number;

export function linear([from, to]: [number, number], [start, end]: [number, number]): Scale {
  // One value has no width: put it in the middle.
  return from === to
    ? () => (start + end) / 2
    : (value) => start + ((value - from) / (to - from)) * (end - start);
}

/** Round numbers around the values, about `count` of them. Whole numbers get whole steps. */
export function niceTicks(low: number, high: number, count: number, whole = false): number[] {
  const from = low === high && low > 0 ? 0 : low;
  const to = low === high ? (high > 0 ? high : high + 1) : high;
  const rough = (to - from) / Math.max(1, count);
  const power = 10 ** Math.floor(Math.log10(rough));
  const times = [1, 2, 2.5, 5, 10].find((step) => step * power >= rough * 0.999) ?? 10;
  const step = whole ? Math.max(1, Math.ceil(times * power)) : times * power;
  const first = Math.floor(from / step + 1e-9);
  const last = Math.ceil(to / step - 1e-9);
  return Array.from({ length: last - first + 1 }, (_, index) =>
    Number(((first + index) * step).toPrecision(12)),
  );
}

/** Where an axis starts and ends. Zero is left out only when it would flatten the line. */
export function extent(values: number[], fromZero: boolean): [number, number] {
  const low = values.reduce((a, b) => Math.min(a, b), Infinity);
  const high = values.reduce((a, b) => Math.max(a, b), -Infinity);
  if (values.length === 0) {
    return [0, 1];
  }
  if (fromZero || low <= 0 || low < 0.6 * high) {
    return [Math.min(0, low), Math.max(0, high)];
  }
  return [low, high];
}

export interface Tick {
  at: number;
  label: string;
}

const MONTH_STEPS = [1, 2, 3, 6, 12, 24, 60, 120, 240];
const DAY_STEPS = [1, 2, 7, 14];
const HOUR_STEPS = [1, 3, 6, 12];

const numberOf = (day: Date) => dayNumber(isoDay(day));

function every(from: number, to: number, step: number): number[] {
  const first = Math.ceil(from / step - 1e-9);
  const last = Math.floor(to / step + 1e-9);
  return Array.from({ length: Math.max(0, last - first + 1) }, (_, index) => (first + index) * step);
}

function monthStarts(from: number, to: number, step: number): number[] {
  const start = dayOf(from);
  const end = dayOf(to);
  const index = (day: Date) => day.getFullYear() * 12 + day.getMonth();
  return every(index(start), index(end), step)
    .map((months) => numberOf(new Date(Math.floor(months / 12), months % 12, 1)))
    .filter((day) => day >= from && day <= to);
}

/** Ticks on the calendar: on the points themselves when they fit, otherwise on round dates that
 * are never finer than the data. */
export function timeTicks(points: number[], unit: Unit | null, most: number): Tick[] {
  const from = Math.min(...points);
  const to = Math.max(...points);
  const label = (days: number[], as: Unit | null): Tick[] =>
    days.map((day, index) => {
      const before = days[index - 1];
      return { at: day, label: formatTick(dayOf(day), as, before === undefined ? null : dayOf(before)) };
    });
  if (points.some((point) => !Number.isInteger(point)) && to - from <= 2) {
    const step = HOUR_STEPS.find((hours) => ((to - from) * 24) / hours <= most) ?? 24;
    return every(from, to, step / 24).map((at) => ({ at, label: clock(at) }));
  }
  if (points.length <= most) {
    return label(points.map(Math.floor).filter((day, index, all) => day !== all[index - 1]), unit);
  }
  if (unit === null || unit === "day" || unit === "week") {
    const step = DAY_STEPS.find((days) => (to - from) / days <= most && (unit !== "week" || days >= 7));
    if (step !== undefined) {
      const days = every(0, to - from, step).map((offset) => Math.floor(from) + offset);
      return label(days, "day");
    }
  }
  const finest = unit === "year" ? 12 : unit === "quarter" ? 3 : 1;
  const months = (to - from) / 30.4;
  const step = MONTH_STEPS.find((size) => size >= finest && months / size <= most) ?? 240;
  return label(monthStarts(from, to, step), step >= 12 ? "year" : unit === "quarter" ? "quarter" : "month");
}

function clock(at: number): string {
  const minutes = Math.round((at - Math.floor(at)) * 1440);
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}
