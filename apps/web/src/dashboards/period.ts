import type { Between, DateRange } from "@/dashboards/types";

export const PERIODS: { preset: Exclude<DateRange["preset"], "custom" | undefined>; label: string }[] = [
  { preset: "all", label: "All dates" },
  { preset: "last_7_days", label: "Last 7 days" },
  { preset: "last_30_days", label: "Last 30 days" },
  { preset: "last_90_days", label: "Last 90 days" },
  { preset: "last_12_months", label: "Last 12 months" },
  { preset: "this_month", label: "This month" },
  { preset: "this_year", label: "This year" },
  { preset: "last_year", label: "Last year" },
];

const pad = (value: number) => String(value).padStart(2, "0");

/** A calendar day as the API writes it, in the browser's own time zone. */
export function isoDay(day: Date): string {
  return `${String(day.getFullYear()).padStart(4, "0")}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

export function parseDay(day: string): Date {
  const [year = 1970, month = 1, date = 1] = day.split("-").map(Number);
  return new Date(year, month - 1, date);
}

function shifted(day: Date, { days = 0, months = 0 }: { days?: number; months?: number }): Date {
  return new Date(day.getFullYear(), day.getMonth() + months, day.getDate() + days);
}

/** The days a range covers today; null means every date. */
export function daysOf(range: DateRange, today = new Date()): Between | null {
  const year = today.getFullYear();
  const until = (start: Date) => ({ start: isoDay(start), end: isoDay(today) });
  switch (range.preset) {
    case "custom":
      return { start: range.start ?? null, end: range.end ?? null };
    case "last_7_days":
      return until(shifted(today, { days: -6 }));
    case "last_30_days":
      return until(shifted(today, { days: -29 }));
    case "last_90_days":
      return until(shifted(today, { days: -89 }));
    case "last_12_months":
      return until(shifted(today, { months: -12, days: 1 }));
    case "this_month":
      return until(new Date(year, today.getMonth(), 1));
    case "this_year":
      return until(new Date(year, 0, 1));
    case "last_year":
      return { start: isoDay(new Date(year - 1, 0, 1)), end: isoDay(new Date(year - 1, 11, 31)) };
    default:
      return null;
  }
}

/** The same number of days right before, to compare a figure with. Null without a start and an
 * end, because then there is no "before". */
export function daysBefore(days: Between | null): Between | null {
  if (!days?.start || !days.end) {
    return null;
  }
  const start = parseDay(days.start);
  const length = Math.round((parseDay(days.end).getTime() - start.getTime()) / 86_400_000) + 1;
  return {
    start: isoDay(shifted(start, { days: -length })),
    end: isoDay(shifted(start, { days: -1 })),
  };
}

export function rangeLabel(range: DateRange): string {
  if (range.preset !== "custom") {
    return PERIODS.find((period) => period.preset === range.preset)?.label ?? "All dates";
  }
  const format = (day: string) =>
    parseDay(day).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  if (range.start && range.end) {
    return `${format(range.start)} to ${format(range.end)}`;
  }
  return range.start ? `From ${format(range.start)}` : `Until ${format(range.end ?? "")}`;
}
