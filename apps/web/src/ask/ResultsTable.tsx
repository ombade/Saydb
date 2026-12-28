import { ArrowDown, ArrowUp, Download } from "lucide-react";
import { useMemo, useState } from "react";

import { cellText, download, isNumeric, type Sort, sortRows, toCsv } from "@/ask/table";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const ROW_HEIGHT = 33;
const VISIBLE_ROWS = 12;
const OVERSCAN = 6;

/** The rows of an answer. Only the rows in view are in the page, so 1,000 rows stay quick. */
export function ResultsTable({
  columns,
  rows,
  truncated,
}: {
  columns: string[];
  rows: unknown[][];
  truncated: boolean;
}) {
  const [scrollTop, setScrollTop] = useState(0);
  const [sort, setSort] = useState<Sort | null>(null);
  const sorted = useMemo(() => (sort ? sortRows(rows, sort) : rows), [rows, sort]);
  const numeric = useMemo(() => columns.map((_, column) => isNumeric(rows, column)), [columns, rows]);
  const first = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const last = Math.min(rows.length, first + VISIBLE_ROWS + 2 * OVERSCAN);
  const shown = sorted.slice(first, last);
  return (
    <div>
      <div
        className="overflow-auto rounded-md border border-border bg-card"
        style={{ maxHeight: ROW_HEIGHT * (VISIBLE_ROWS + 1) }}
        onScroll={(event) => {
          setScrollTop(event.currentTarget.scrollTop);
        }}
      >
        <table className="w-full text-left text-sm" aria-rowcount={rows.length + 1}>
          <thead className="sticky top-0 bg-muted">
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
                        "group flex h-8 w-full items-center gap-1 px-3 outline-none hover:bg-border/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                        numeric[index] && "justify-end",
                      )}
                    >
                      {column}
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
          <tbody>
            {first > 0 ? <tr aria-hidden style={{ height: first * ROW_HEIGHT }} /> : null}
            {shown.map((row, index) => (
              <tr
                key={first + index}
                aria-rowindex={first + index + 2}
                className="border-t border-border"
                style={{ height: ROW_HEIGHT }}
              >
                {row.map((value, column) => (
                  <td
                    key={column}
                    className={cn(
                      "max-w-md truncate px-3 whitespace-nowrap",
                      numeric[column] && "text-right tabular-nums",
                      (value === null || value === undefined) && "text-muted-foreground",
                    )}
                  >
                    {cellText(value)}
                  </td>
                ))}
              </tr>
            ))}
            {last < rows.length ? (
              <tr aria-hidden style={{ height: (rows.length - last) * ROW_HEIGHT }} />
            ) : null}
          </tbody>
        </table>
      </div>
      <div className="mt-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <p>
          {rows.length.toLocaleString()} {rows.length === 1 ? "row" : "rows"}
          {truncated ? `, cut at the row limit${sort ? "; sorted among these rows only" : ""}` : ""}
        </p>
        {rows.length > 0 ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="text-xs"
            onClick={() => {
              download("dbsay-result.csv", toCsv(columns, sorted));
            }}
          >
            <Download aria-hidden />
            CSV
          </Button>
        ) : null}
      </div>
    </div>
  );
}

/** Up, then down, then the order the database gave. */
function nextSort(sort: Sort | null, column: number): Sort | null {
  if (sort?.column !== column) {
    return { column, descending: false };
  }
  return sort.descending ? null : { column, descending: true };
}
