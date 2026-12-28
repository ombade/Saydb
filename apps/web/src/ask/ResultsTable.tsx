import { useState } from "react";

const ROW_HEIGHT = 33;
const VISIBLE_ROWS = 12;
const OVERSCAN = 6;

/** Render a value as text. Null shows as an em dash, so it isn't mistaken for "null". */
export function cellText(value: unknown): string {
  if (value === null || value === undefined) {
    return "—";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "bigint") {
    return value.toString();
  }
  return JSON.stringify(value);
}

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
  const first = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const last = Math.min(rows.length, first + VISIBLE_ROWS + 2 * OVERSCAN);
  const shown = rows.slice(first, last);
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
              {columns.map((column) => (
                <th key={column} scope="col" className="px-3 font-medium whitespace-nowrap">
                  {column}
                </th>
              ))}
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
                  <td key={column} className="px-3 whitespace-nowrap">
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
      <p className="mt-1 text-xs text-muted-foreground">
        {rows.length.toLocaleString()} {rows.length === 1 ? "row" : "rows"}
        {truncated ? ", cut at the row limit" : ""}
      </p>
    </div>
  );
}
