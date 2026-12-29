import { isNumeric } from "@/ask/table";
import { isDateText, toNumber } from "@/charts/format";
import { MAX_SERIES } from "@/charts/grid";
import { rankOf } from "@/charts/order";
import type { ChartKind, PlannedChart } from "@/dashboards/types";

export type ChartShape = Pick<PlannedChart, "kind" | "x" | "y" | "series">;

const KINDS: ChartKind[] = ["number", "line", "area", "bar", "pie", "donut", "heatmap", "scatter", "table"];
/** What the API accepts in `y`. */
const MAX_FIGURES = 6;
const MAX_BARS = 50;
const MAX_SLICES = 12;
const MAX_CELLS_ACROSS = 24;
const ID = /(^|_)(id|uuid)$/i;
const STEP = /(^|[_\s])(year|quarter|month|week|weekday|day|dow|hour)$/i;

/** date: calendar days. step: a number that is a place in time, such as an hour. id: a number
 * that isn't a figure. */
type Role = "date" | "step" | "id" | "figure" | "text";

function roleOf(columns: string[], rows: unknown[][], index: number): Role {
  const name = columns[index] ?? "";
  const known = rows.map((row) => row[index]).filter((value) => value !== null && value !== undefined);
  if (known.length > 0 && known.every(isDateText)) {
    return "date";
  }
  if (!isNumeric(rows, index)) {
    return "text";
  }
  return ID.test(name) ? "id" : STEP.test(name) ? "step" : "figure";
}

const count = (rows: unknown[][], ...indexes: number[]) =>
  new Set(rows.map((row) => JSON.stringify(indexes.map((index) => row[index] ?? null)))).size;

/** The figures that can share one axis with the first: a count of 40 next to a revenue of 60,000
 * would be a flat line at the bottom. */
function sharing(rows: unknown[][], figures: number[]): number[] {
  const most = (index: number) =>
    rows.reduce((top, row) => Math.max(top, Math.abs(toNumber(row[index]) ?? 0)), 0);
  const [first] = figures;
  if (first === undefined) {
    return [];
  }
  const size = most(first);
  return figures
    .filter((index) => index === first || (most(index) <= size * 20 && most(index) >= size / 20))
    .slice(0, MAX_FIGURES);
}

/** The chart that fits a result best, for an answer from Ask that becomes a chart. */
export function guessShape(columns: string[], rows: unknown[][]): ChartShape {
  const table: ChartShape = { kind: "table", x: null, y: [], series: null };
  const roles = columns.map((_, index) => roleOf(columns, rows, index));
  const having = (role: Role) => roles.flatMap((found, index) => (found === role ? [index] : []));
  const name = (index: number | undefined) => (index === undefined ? null : (columns[index] ?? null));
  const names = (indexes: number[]) => indexes.flatMap((index) => columns.slice(index, index + 1));
  const [dates, texts, steps, ids, figures] = [
    having("date"),
    having("text"),
    having("step"),
    having("id"),
    having("figure"),
  ];
  // Columns are found by name, so two with one name can't be told apart.
  if (rows.length === 0 || new Set(columns).size < columns.length) {
    return table;
  }
  if (rows.length === 1) {
    return columns.length === 1 && isNumeric(rows, 0) ? { ...table, kind: "number", y: names([0]) } : table;
  }
  const [figure] = figures;
  if (figure === undefined) {
    return table;
  }
  const [when] = dates.length > 0 ? dates : texts.length === 0 ? steps : [];
  if (when !== undefined && dates.length <= 1) {
    if (texts.length === 0 && count(rows, when) === rows.length) {
      return { kind: "line", x: name(when), y: names(sharing(rows, figures)), series: null };
    }
    const [by] = texts;
    if (by !== undefined && texts.length === 1 && figures.length === 1) {
      return count(rows, by) <= MAX_SERIES && count(rows, when, by) === rows.length
        ? { kind: "line", x: name(when), y: names(figures), series: name(by) }
        : table;
    }
    return table;
  }
  if (dates.length > 0) {
    return table;
  }
  const [label, second] = texts.length > 0 ? texts : ids;
  if (label !== undefined && second === undefined) {
    return rows.length <= MAX_BARS && count(rows, label) === rows.length
      ? { kind: "bar", x: name(label), y: names(sharing(rows, figures)), series: null }
      : table;
  }
  if (label !== undefined && second !== undefined && texts.length === 2 && figures.length === 1) {
    const [one, other] = [count(rows, label), count(rows, second)];
    const few = Math.max(one, other) <= MAX_CELLS_ACROSS && Math.min(one, other) > 1;
    if (few && count(rows, label, second) === rows.length) {
      const [x, series] = one >= other ? [label, second] : [second, label];
      return { kind: "heatmap", x: name(x), y: names(figures), series: name(series) };
    }
  }
  return table;
}

/** The kinds a chart can change to with the same query, its own kind first. `rows` tells how
 * many parts there are and which columns hold figures. */
export function kindsFor(shape: ChartShape, columns: string[], rows: unknown[][]): ChartKind[] {
  const others = KINDS.filter(
    (kind) => kind !== shape.kind && works(withKind(shape, kind, columns, rows), columns, rows),
  );
  return [shape.kind, ...others];
}

function works(shape: ChartShape, columns: string[], rows: unknown[][]): boolean {
  if (shape.kind === "table") {
    return true;
  }
  const at = (name: string | null | undefined) => (typeof name === "string" ? columns.indexOf(name) : -1);
  const [x, series] = [at(shape.x), at(shape.series)];
  const ys = shape.y.map(at);
  const [y] = ys;
  if (y === undefined || !ys.every((index) => index !== -1 && isNumeric(rows, index))) {
    return false;
  }
  if (shape.kind === "number") {
    return rows.length === 1;
  }
  if (x === -1 || rows.length < 2) {
    return false;
  }
  if (shape.kind === "scatter") {
    return isNumeric(rows, x) && x !== y;
  }
  const once = count(rows, x, ...(series === -1 ? [] : [series])) === rows.length;
  if (!once) {
    return false;
  }
  const isDate = roleOf(columns, rows, x) === "date";
  switch (shape.kind) {
    case "line":
    case "area":
      return rankOf(rows.map((row) => row[x])) !== null && count(rows, x) > 1;
    case "bar":
      return true;
    case "pie":
    case "donut":
      return (
        series === -1 &&
        ys.length === 1 &&
        !isDate &&
        rows.length <= MAX_SLICES &&
        rows.every((row) => (toNumber(row[y]) ?? 0) >= 0)
      );
    default:
      return series !== -1 && ys.length === 1;
  }
}

/** The same chart as another kind, with its columns moved to where that kind needs them. Columns
 * the new kind doesn't draw stay in the shape, so changing back finds them. */
export function withKind(
  shape: ChartShape,
  kind: ChartKind,
  columns: string[],
  rows: unknown[][],
): ChartShape {
  if (kind === shape.kind || kind === "table") {
    return { ...shape, kind };
  }
  if (shape.y.length === 0 || (!shape.x && kind !== "number")) {
    const guess = guessShape(columns, rows);
    // A single figure has no x to give, and asking again would never end.
    return guess.y.length > 0 && (guess.x || kind === "number")
      ? withKind(guess, kind, columns, rows)
      : { ...shape, kind };
  }
  const roles = columns.map((_, index) => roleOf(columns, rows, index));
  const role = (name: string | null | undefined) =>
    typeof name === "string" ? roles[columns.indexOf(name)] : undefined;
  const { x, y } = shape;
  if (kind === "scatter" && role(x) !== "figure") {
    const [across, up] = y;
    // The category becomes the name of each point.
    return across !== undefined && up !== undefined && !shape.series
      ? { kind, x: across, y: [up], series: x }
      : { ...shape, kind };
  }
  if (kind !== "scatter" && kind !== "number" && x && role(x) === "figure") {
    const category = shape.series ?? columns.find((_, index) => roles[index] === "text" || roles[index] === "date");
    if (category !== undefined) {
      return { kind, x: category, y: [x, ...y], series: null };
    }
  }
  return { ...shape, kind };
}
