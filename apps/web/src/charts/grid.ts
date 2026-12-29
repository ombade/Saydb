import { filterFor } from "@/charts/filters";
import { columnLabel, dayNumber, type Format, isDateText, labelOf, toNumber, type Unit, unitOf } from "@/charts/format";
import { rankOf } from "@/charts/order";
import type { ChartData, ClickedValue, StoredChart } from "@/dashboards/types";

export const MAX_SERIES = 8;
export const OTHER = "Other";
/** Grey, so it doesn't pass for a series, and light enough not to stand out. */
const OTHER_COLOUR = "color-mix(in oklab, var(--muted-foreground) 70%, var(--card))";

export type Drawn = Pick<StoredChart, "x" | "y" | "series" | "format" | "colour">;

export interface Category {
  label: string;
  /** Days since 1970, when the x column holds dates. */
  day: number | null;
  raw: unknown;
  filter: ClickedValue | null;
}

export interface Series {
  name: string;
  raw: unknown;
  colour: string;
  other: boolean;
  /** One per category; null where there is no figure. */
  values: (number | null)[];
  filter: ClickedValue | null;
}

/** The rows as categories (x) by series. */
export interface Grid {
  categories: Category[];
  series: Series[];
  /** The declared or evident unit of the dates on x. */
  unit: Unit | null;
  time: boolean;
  format: Format;
  /** Whether adding figures up means something: averages and percentages don't add up. */
  adds: boolean;
  /** The palette colour, from 1, that the first series gets. */
  first: number;
}

const NOT_A_SUM = /(^|[_\s])(avg|average|mean|median|rate|ratio|min|max|share|pct|percent)([_\s]|$)/i;

/** Colours keep the palette's order from `first` on, so that neighbours stay easy to tell apart. */
export const colourOf = (index: number, first: number) => `var(--chart-${((index + first - 1) % MAX_SERIES) + 1})`;

export const firstColour = (chart: Drawn) => chart.colour ?? 1;

export function columnIndex(data: ChartData, name: string | null | undefined): number {
  return name === null || name === undefined ? -1 : data.columns.findIndex((column) => column.name === name);
}

export const adds = (chart: Drawn) =>
  chart.format !== "percent" && !chart.y.some((name) => NOT_A_SUM.test(name));

/** Null when the chart names columns the result doesn't have. `sorted` puts x in its own order
 * (weekdays, numbers) and not in the order of the rows; dates always are. */
export function gridOf(
  chart: Drawn,
  data: ChartData,
  { sorted = false, most = MAX_SERIES }: { sorted?: boolean; most?: number } = {},
): Grid | null {
  const x = columnIndex(data, chart.x);
  const ys = chart.y.map((name) => columnIndex(data, name)).filter((index) => index !== -1);
  const by = columnIndex(data, chart.series);
  const [firstY] = ys;
  if (x === -1 || firstY === undefined) {
    return null;
  }
  const { rows } = data;
  const unit = unitOf(data.columns[x]?.unit, rows.map((row) => row[x]));
  const category = (raw: unknown): Category => ({
    label: labelOf(raw, unit),
    day: isDateText(raw) ? dayNumber(raw) : null,
    raw,
    filter: filterFor(data.columns[x], raw),
  });
  const additive = adds(chart);
  const first = firstColour(chart);
  let grid: Pick<Grid, "categories" | "series">;
  if (by === -1) {
    grid = {
      categories: rows.map((row) => category(row[x])),
      series: ys.map((y, index) => ({
        name: columnLabel(data.columns[y]?.name ?? ""),
        raw: null,
        colour: colourOf(index, first),
        other: false,
        values: rows.map((row) => toNumber(row[y])),
        filter: null,
      })),
    };
  } else {
    const seriesUnit = unitOf(data.columns[by]?.unit, rows.map((row) => row[by]));
    const xs = distinct(rows.map((row) => row[x]));
    const names = distinct(rows.map((row) => row[by]));
    const cells = names.values.map(() => xs.values.map((): number | null => null));
    for (const row of rows) {
      const line = cells[names.at(row[by])];
      const column = xs.at(row[x]);
      const value = toNumber(row[firstY]);
      if (line && value !== null) {
        line[column] = additive ? (line[column] ?? 0) + value : (line[column] ?? value);
      }
    }
    grid = {
      categories: xs.values.map(category),
      series: names.values.map((raw, index) => ({
        name: labelOf(raw, seriesUnit),
        raw,
        colour: colourOf(index, first),
        other: false,
        values: cells[index] ?? [],
        filter: filterFor(data.columns[by], raw),
      })),
    };
  }
  const time = grid.categories.length > 0 && grid.categories.every((entry) => entry.day !== null);
  const ordered = time || sorted ? inOrder(grid) : grid;
  return {
    ...ordered,
    series: folded(ordered.series, most, additive, first),
    unit,
    time,
    format: chart.format,
    adds: additive,
    first,
  };
}

export const hasFigures = (grid: Grid) =>
  grid.series.some((series) => series.values.some((value) => value !== null));

function distinct(raw: unknown[]): { values: unknown[]; at: (value: unknown) => number } {
  const places = new Map<string, number>();
  const values: unknown[] = [];
  const key = (value: unknown) => JSON.stringify(value ?? null);
  for (const value of raw) {
    if (!places.has(key(value))) {
      places.set(key(value), values.length);
      values.push(value);
    }
  }
  return { values, at: (value) => places.get(key(value)) ?? 0 };
}

function inOrder({ categories, series }: Pick<Grid, "categories" | "series">) {
  const rank = rankOf(categories.map((category) => category.raw));
  if (!rank) {
    return { categories, series };
  }
  const order = categories
    .map((category, index) => ({ index, rank: rank(category.raw) }))
    .sort((a, b) => (a.rank === b.rank ? a.index - b.index : a.rank - b.rank))
    .map((entry) => entry.index);
  const pick = <T>(items: T[]) => order.flatMap((index) => items.slice(index, index + 1));
  return {
    categories: pick(categories),
    series: series.map((line) => ({ ...line, values: pick(line.values) })),
  };
}

/** Keeps the largest `most` series, in the order they came, and adds the rest up. */
function folded(series: Series[], most: number, additive: boolean, first: number): Series[] {
  if (series.length <= most) {
    return series;
  }
  const size = (line: Series) => line.values.reduce<number>((sum, value) => sum + Math.abs(value ?? 0), 0);
  const largest = new Set([...series].sort((a, b) => size(b) - size(a)).slice(0, most));
  const rest = series.filter((line) => !largest.has(line));
  const values = (rest[0]?.values ?? []).map((_, column) => {
    const known = rest.map((line) => line.values[column] ?? null).filter((value) => value !== null);
    const sum = known.reduce((total, value) => total + value, 0);
    return known.length === 0 ? null : additive ? sum : sum / known.length;
  });
  return [
    ...series.filter((line) => largest.has(line)).map((line, index) => ({
      ...line,
      colour: colourOf(index, first),
    })),
    {
      name: additive ? OTHER : `${OTHER} (average)`,
      raw: null,
      colour: OTHER_COLOUR,
      other: true,
      values,
      filter: null,
    },
  ];
}

export interface Part {
  name: string;
  value: number;
  colour: string;
  other: boolean;
  filter: ClickedValue | null;
}

export const MAX_PARTS = 6;

/** The parts of a pie, largest first; past six, the smallest become "Other". Null when a pie
 * can't show them: a negative figure, or nothing to divide. */
export function partsOf(grid: Grid): Part[] | null {
  const values = grid.series[0]?.values ?? [];
  const parts = grid.categories.flatMap((category, index) => {
    const value = values[index] ?? null;
    return value === null ? [] : [{ name: category.label, value, filter: category.filter }];
  });
  if (parts.some((part) => part.value < 0) || parts.every((part) => part.value === 0)) {
    return null;
  }
  const sorted = parts.sort((a, b) => b.value - a.value);
  const kept = sorted.length > MAX_PARTS ? sorted.slice(0, MAX_PARTS - 1) : sorted;
  const rest = sorted.slice(kept.length);
  const drawn = kept.map((part, index) => ({ ...part, colour: colourOf(index, grid.first), other: false }));
  return rest.length === 0
    ? drawn
    : [
        ...drawn,
        {
          name: OTHER,
          value: rest.reduce((sum, part) => sum + part.value, 0),
          colour: OTHER_COLOUR,
          other: true,
          filter: null,
        },
      ];
}
