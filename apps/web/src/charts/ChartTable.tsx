import { ArrowDown, ArrowUp } from "lucide-react";
import { type KeyboardEvent, useMemo, useState } from "react";

import { cellText, isNumeric, type Sort, sortRows } from "@/ask/table";
import { EmptyChart } from "@/charts/EmptyChart";
import { filterFor, isSelected } from "@/charts/filters";
import { columnLabel, formatValue, isDateText, labelOf, toNumber, unitOf } from "@/charts/format";
import { READABLE } from "@/charts/marks";
import { useSize } from "@/charts/useSize";
import type { ChartData, PlannedChart, Selection, StoredChart } from "@/dashboards/types";
import { cn } from "@/lib/utils";

const ROW_HEIGHT = 33;
const OVERSCAN = 6;

export interface ChartTableProps {
  chart: StoredChart;
  data: ChartData;
  selected?: Selection | null;
  onSelect?: (selection: Selection) => void;
}

/** The rows of a chart as a table that fills its parent. Only the rows in view are in the page. */
export function ChartTable({ chart, data, selected, onSelect }: ChartTableProps) {
  const [measure, size] = useSize();
  const [scrollTop, setScrollTop] = useState(0);
  const [sort, setSort] = useState<Sort | null>(null);
  const [stop, setStop] = useState({ row: 0, column: 0 });
  const { columns, rows } = data;
  const sorted = useMemo(() => (sort ? sortRows(rows, sort) : rows), [rows, sort]);
  const units = useMemo(
    () => columns.map((column, index) => unitOf(column.unit, rows.map((row) => row[index]))),
    [columns, rows],
  );
  const numeric = useMemo(() => columns.map((_, index) => isNumeric(rows, index)), [columns, rows]);
  if (rows.length === 0) {
    return <EmptyChart />;
  }

  const first = Math.max(0, Math.min(rows.length - 1, Math.floor(scrollTop / ROW_HEIGHT)) - OVERSCAN);
  const last = Math.min(rows.length, first + Math.ceil((size?.height ?? 240) / ROW_HEIGHT) + 2 * OVERSCAN);
  const clickable = columns.map((column) => Boolean(onSelect && column.column));
  const [firstClickable] = clickable.flatMap((can, index) => (can ? [index] : []));
  // The cell that Tab goes to has to be one that is in the page.
  const tab =
    stop.row >= first && stop.row < last && clickable[stop.column]
      ? stop
      : { row: Math.ceil(scrollTop / ROW_HEIGHT), column: firstClickable ?? 0 };

  const move = (event: KeyboardEvent<HTMLTableSectionElement>) => {
    const way = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[event.key];
    const from = event.target instanceof HTMLElement ? event.target.dataset.cell?.split(":").map(Number) : undefined;
    const [row, column] = from ?? [];
    if (!way || row === undefined || column === undefined) {
      return;
    }
    event.preventDefault();
    let next = column + (way[1] ?? 0);
    while (way[1] && next >= 0 && next < columns.length && !clickable[next]) {
      next += way[1];
    }
    event.currentTarget
      .querySelector<HTMLElement>(`[data-cell="${row + (way[0] ?? 0)}:${next}"]`)
      ?.focus();
  };

  return (
    <div className={cn("flex h-full flex-col text-foreground", READABLE)}>
      <div
        ref={measure}
        className="min-h-0 flex-1 overflow-auto rounded-md border border-border"
        onScroll={(event) => {
          setScrollTop(event.currentTarget.scrollTop);
        }}
      >
        <table className="w-full text-left text-sm" aria-label={chart.title} aria-rowcount={rows.length + 1}>
          <thead className="sticky top-0 z-10 bg-muted">
            <tr style={{ height: ROW_HEIGHT }}>
              {columns.map((column, index) => {
                const by = sort?.column === index ? sort : null;
                const Arrow = by?.descending ? ArrowDown : ArrowUp;
                return (
                  <th
                    key={index}
                    scope="col"
                    aria-sort={by ? (by.descending ? "descending" : "ascending") : undefined}
                    className="p-0 font-medium whitespace-nowrap"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setSort(nextSort(sort, index));
                      }}
                      className={cn(
                        "group flex h-8 w-full items-center gap-1 px-2.5 outline-none hover:bg-border/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                        numeric[index] && "justify-end",
                      )}
                    >
                      {columnLabel(column.name)}
                      <Arrow
                        aria-hidden
                        className={cn("size-3", by ? "text-primary" : "opacity-0 group-hover:opacity-50")}
                      />
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody onKeyDown={move}>
            {first > 0 ? <tr aria-hidden style={{ height: first * ROW_HEIGHT }} /> : null}
            {sorted.slice(first, last).map((row, offset) => (
              <tr
                key={first + offset}
                aria-rowindex={first + offset + 2}
                className="border-t border-border"
                style={{ height: ROW_HEIGHT }}
              >
                {columns.map((column, index) => {
                  const at = first + offset;
                  const value = row[index];
                  const text = cell(value, column.name, chart, units[index] ?? null);
                  const filter = clickable[index] ? filterFor(column, value) : null;
                  const chosen = isSelected(selected, chart.id, filter ? [filter] : null);
                  const none = value === null || value === undefined;
                  return (
                    <td
                      key={index}
                      className={cn(
                        "max-w-md truncate px-2.5 whitespace-nowrap",
                        numeric[index] && "text-right tabular-nums",
                        none && "text-muted-foreground",
                        chosen && "bg-primary/15 font-medium",
                      )}
                    >
                      {filter ? (
                        <button
                          type="button"
                          data-cell={`${at}:${index}`}
                          tabIndex={tab.row === at && tab.column === index ? 0 : -1}
                          aria-pressed={chosen}
                          onFocus={() => {
                            setStop({ row: at, column: index });
                          }}
                          onClick={() => {
                            onSelect?.({ chartId: chart.id, label: labelOf(value, units[index] ?? null), filters: [filter] });
                          }}
                          className="max-w-full truncate rounded-sm underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          {text}
                        </button>
                      ) : (
                        text
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
            {last < rows.length ? (
              <tr aria-hidden style={{ height: (rows.length - last) * ROW_HEIGHT }} />
            ) : null}
          </tbody>
        </table>
      </div>
      {data.truncated ? (
        <p className="mt-1 text-xs text-muted-foreground">
          The first {rows.length.toLocaleString("en")} rows{sort ? ", sorted among these only" : ""}
        </p>
      ) : null}
    </div>
  );
}

/** The chart's figures in its format; other numbers, such as an id, as they are. */
function cell(value: unknown, name: string, chart: PlannedChart, unit: Parameters<typeof labelOf>[1]): string {
  const number = chart.y.includes(name) ? toNumber(value) : null;
  if (number !== null) {
    return formatValue(number, chart.format);
  }
  return isDateText(value) ? labelOf(value, unit) : cellText(value);
}

/** Up, then down, then the order the database gave. */
function nextSort(sort: Sort | null, column: number): Sort | null {
  if (sort?.column !== column) {
    return { column, descending: false };
  }
  return sort.descending ? null : { column, descending: true };
}
