import { Rows3, X } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { selectionLabel } from "@/dashboards/page/labels";
import { RangePicker } from "@/dashboards/page/RangePicker";
import { RowsDialog } from "@/dashboards/page/RowsDialog";
import type { Between, DateRange, Selection } from "@/dashboards/types";

/** What every chart is narrowed to: the dates, and the value someone clicked. */
export function FilterRow({
  dashboardId,
  range,
  days,
  selection,
  hasRows,
  onRange,
  onClear,
}: {
  dashboardId: string;
  range: DateRange;
  days: Between | null;
  selection: Selection | null;
  /** Whether the clicked chart can list the rows behind the value. */
  hasRows: boolean;
  onRange: (range: DateRange) => void;
  onClear: () => void;
}) {
  const [rowsOf, setRowsOf] = useState<Selection | null>(null);
  return (
    <section aria-label="Filters" className="flex min-h-8 flex-wrap items-center gap-2">
      <RangePicker range={range} onChange={onRange} />
      {selection ? (
        <>
          <span className="flex h-8 max-w-full min-w-0 animate-enter items-center gap-1 rounded-full border border-primary/40 bg-primary/10 pr-1 pl-3 text-sm font-medium text-primary">
            <span className="truncate">{selectionLabel(selection)}</span>
            <button
              type="button"
              aria-label={`Clear ${selectionLabel(selection)}`}
              className="grid size-6 shrink-0 place-items-center rounded-full outline-none hover:bg-primary/15 focus-visible:ring-2 focus-visible:ring-ring print:hidden"
              onClick={onClear}
            >
              <X aria-hidden className="size-3.5" />
            </button>
          </span>
          {hasRows ? (
            <Button
              variant="ghost"
              size="sm"
              className="print:hidden"
              onClick={() => {
                setRowsOf(selection);
              }}
            >
              <Rows3 aria-hidden />
              See the rows
            </Button>
          ) : null}
        </>
      ) : null}
      {rowsOf ? (
        <RowsDialog
          dashboardId={dashboardId}
          selection={rowsOf}
          range={days}
          onClose={() => {
            setRowsOf(null);
          }}
        />
      ) : null}
    </section>
  );
}
