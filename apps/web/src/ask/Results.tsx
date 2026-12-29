import { ChartColumn, Table2 } from "lucide-react";
import { lazy, Suspense, useMemo, useState } from "react";

import { ResultsTable } from "@/ask/ResultsTable";
import { guessShape } from "@/charts/fit";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

// Loaded when a chart is first shown: most answers are read as rows.
const ChartView = lazy(async () => ({ default: (await import("@/charts/ChartView")).ChartView }));

/** Rows as a table, or as the chart that fits them best if there is one. Drawn in the browser. */
export function Results({
  title,
  columns,
  rows,
  truncated,
}: {
  /** What the chart is about, for people who can't see it. */
  title: string;
  columns: string[];
  rows: unknown[][];
  truncated: boolean;
}) {
  const [charted, setCharted] = useState(false);
  const shape = useMemo(() => guessShape(columns, rows), [columns, rows]);
  const fits = shape.kind !== "table" && shape.kind !== "number";
  const shown = fits && charted;
  return (
    <div className="flex flex-col gap-2">
      {fits ? (
        <Button
          size="sm"
          variant="ghost"
          className="self-end"
          onClick={() => {
            setCharted(!charted);
          }}
        >
          {shown ? <Table2 aria-hidden /> : <ChartColumn aria-hidden />}
          {shown ? "Show as table" : "Show as chart"}
        </Button>
      ) : null}
      {shown ? (
        <>
          <div className="h-80 rounded-lg border border-border bg-card p-3">
            <Suspense fallback={<Skeleton lines={5} />}>
              <ChartView
                chart={{ ...shape, id: "result", title, sql: "", date_column: null, format: "number", width: 12, height: 2 }}
                data={{
                  columns: columns.map((name) => ({ name, column: null, unit: null })),
                  rows,
                  truncated,
                  sql: "",
                  elapsed_ms: 0,
                  warnings: [],
                  range_applied: null,
                  narrowed_by: [],
                  has_rows_behind: false,
                }}
              />
            </Suspense>
          </div>
          {truncated ? (
            <p className="text-xs text-muted-foreground">The result was cut at the row limit, so the chart is missing rows.</p>
          ) : null}
        </>
      ) : (
        <ResultsTable columns={columns} rows={rows} truncated={truncated} />
      )}
    </div>
  );
}
