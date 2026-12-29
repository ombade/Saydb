import { cellText } from "@/ask/table";
import { parseDay } from "@/dashboards/period";
import type { PlannedChart } from "@/dashboards/types";

export type Format = PlannedChart["format"];
export type Unit = "day" | "week" | "month" | "quarter" | "year";

const NUMBER = /^-?\d+(\.\d+)?(e[+-]?\d+)?$/i;
const DATE = /^\d{4}-\d{2}-\d{2}($|[T ])/;
const MIDNIGHT = /^$|^[T ]00:00(:00(\.0+)?)?(Z|[+-]\d{2}(:?\d{2})?)?$/;

/** The words around the figures are English, so the figures are written the English way too. */
const LOCALE = "en";
const plain = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 2 });
const tiny = new Intl.NumberFormat(LOCALE, { maximumSignificantDigits: 2 });
const money = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const share = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });
const compact = new Intl.NumberFormat(LOCALE, { notation: "compact", maximumFractionDigits: 1 });
const monthName = new Intl.DateTimeFormat(LOCALE, { month: "short" });

/** A figure from a cell: decimals arrive as text. Null for anything that isn't a number. */
export function toNumber(value: unknown): number | null {
  if (typeof value === "string" ? !NUMBER.test(value.trim()) : typeof value !== "number") {
    return null;
  }
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export function formatValue(value: number, format: Format): string {
  // Rounding can leave "-0", which reads as a mistake.
  const figure = value === 0 ? 0 : value;
  if (format === "money") {
    return money.format(figure).replace(/^-(0\.00)$/, "$1");
  }
  if (format === "percent") {
    return `${share.format(figure).replace(/^-0$/, "0")}%`;
  }
  return figure !== 0 && Math.abs(figure) < 0.01 ? tiny.format(figure) : plain.format(figure);
}

/** For axes and labels on marks. In full below 10,000, then 12.9K. */
export function formatShort(value: number, format: Format): string {
  if (value === 0) {
    return format === "percent" ? "0%" : "0";
  }
  if (Math.abs(value) >= 10_000) {
    return compact.format(value) + (format === "percent" ? "%" : "");
  }
  // Cents say nothing at this size, but 0.99 without them would be wrong.
  return formatValue(value, format === "money" && Math.abs(value) >= 100 ? "number" : format).replace(
    /(\d{3})\.\d+(%?)$/,
    "$1$2",
  );
}

export function formatShare(part: number): string {
  const percent = part * 100;
  return percent > 0 && percent < 0.1 ? "under 0.1%" : `${share.format(percent)}%`;
}

export function isDateText(value: unknown): value is string {
  return typeof value === "string" && DATE.test(value);
}

const hasTime = (text: string) => !MIDNIGHT.test(text.slice(10));

/** Days since 1970 of the calendar day as written, with the time of day as a fraction. Counted
 * in days, so a change to summer time doesn't move anything. */
export function dayNumber(text: string): number {
  const day = parseDay(text.slice(0, 10));
  const whole = Date.UTC(day.getFullYear(), day.getMonth(), day.getDate()) / 86_400_000;
  if (!hasTime(text)) {
    return whole;
  }
  const [hours = 0, minutes = 0, seconds = 0] = text.slice(11, 19).split(":").map(Number);
  return whole + (hours * 3600 + minutes * 60 + seconds) / 86_400;
}

/** The local calendar day of a day number. */
export function dayOf(number: number): Date {
  const utc = new Date(Math.floor(number) * 86_400_000);
  return new Date(utc.getUTCFullYear(), utc.getUTCMonth(), utc.getUTCDate());
}

export const month = (day: Date) => monthName.format(day);
const quarter = (day: Date) => `Q${Math.floor(day.getMonth() / 3) + 1}`;

/** A date as text. Without a unit it is a day, with the time when there is one. */
export function formatDate(text: string, unit: Unit | null): string {
  const day = parseDay(text.slice(0, 10));
  const year = day.getFullYear();
  const written = `${day.getDate()} ${month(day)} ${year}`;
  switch (unit) {
    case "year":
      return String(year);
    case "quarter":
      return `${quarter(day)} ${year}`;
    case "month":
      return `${month(day)} ${year}`;
    case "week":
      return `Week of ${written}`;
    case "day":
      return written;
    default:
      return hasTime(text) ? `${written}, ${text.slice(11, 16)}` : written;
  }
}

/** Without a unit from the API: several dates that are all the first of a month are months. */
export function unitOf(declared: Unit | null | undefined, values: unknown[]): Unit | null {
  if (declared) {
    return declared;
  }
  const days = new Set(values.filter(isDateText));
  return days.size > 1 && [...days].every((day) => /^\d{4}-\d{2}-01($|[T ]00:00(:00)?)/.test(day))
    ? "month"
    : null;
}

/** The short form for an axis, where `before` is the tick to its left: the year is written only
 * where it changes. */
export function formatTick(day: Date, unit: Unit | null, before: Date | null): string {
  const year = day.getFullYear();
  const newYear = before?.getFullYear() !== year;
  if (unit === "year") {
    return String(year);
  }
  if (unit === "quarter" || unit === "month") {
    const name = unit === "quarter" ? quarter(day) : month(day);
    return newYear ? `${name} ${year}` : name;
  }
  return newYear ? `${day.getDate()} ${month(day)} ${year}` : `${day.getDate()} ${month(day)}`;
}

/** A category, series or cell that isn't a figure, as people read it. */
export function labelOf(value: unknown, unit: Unit | null): string {
  if (value === null || value === undefined) {
    return "No value";
  }
  if (isDateText(value)) {
    return formatDate(value, unit);
  }
  // to_char pads month and weekday names with spaces.
  return cellText(value).trim() || "Empty";
}

/** "rental_count" is a name for a query, "Rental count" one for a reader. */
export function columnLabel(name: string): string {
  const words = name.replaceAll("_", " ").trim();
  return words === "" ? name : words.charAt(0).toUpperCase() + words.slice(1);
}
