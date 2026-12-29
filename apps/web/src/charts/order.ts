import { dayNumber, isDateText, toNumber } from "@/charts/format";

const WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
const MONTHS = [
  "january", "february", "march", "april", "may", "june",
  "july", "august", "september", "october", "november", "december",
];

/** The place of a name written in full or cut short: "Tuesday", "Tues", "Tue". */
function place(value: unknown, names: string[]): number | null {
  const word = typeof value === "string" ? value.trim().toLowerCase() : "";
  const index = word.length < 3 ? -1 : names.findIndex((name) => name.startsWith(word));
  return index === -1 ? null : index;
}

/** What to sort by when values have an order of their own (weekdays, months, dates, numbers), or
 * null when they have none and keep the order they came in. Nulls are left out of the decision. */
export function rankOf(values: unknown[]): ((value: unknown) => number) | null {
  const known = values.filter((value) => value !== null && value !== undefined);
  const ways: ((value: unknown) => number | null)[] = [
    toNumber,
    (value) => (isDateText(value) ? dayNumber(value) : null),
    (value) => place(value, WEEKDAYS),
    (value) => place(value, MONTHS),
  ];
  const way = ways.find((rank) => known.every((value) => rank(value) !== null));
  return known.length > 0 && way ? (value) => way(value) ?? Number.POSITIVE_INFINITY : null;
}
