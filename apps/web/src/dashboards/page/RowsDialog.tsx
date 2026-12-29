import { useEffect } from "react";

import { ResultsTable } from "@/ask/ResultsTable";
import { ErrorNote } from "@/components/ErrorNote";
import { Skeleton } from "@/components/ui/skeleton";
import { selectionLabel } from "@/dashboards/page/labels";
import { Modal } from "@/dashboards/page/Modal";
import { useRowsBehind } from "@/dashboards/queries";
import type { Between, Selection } from "@/dashboards/types";

/** The rows a clicked value adds up. */
export function RowsDialog({
  dashboardId,
  selection,
  range,
  onClose,
}: {
  dashboardId: string;
  selection: Selection;
  range: Between | null;
  onClose: () => void;
}) {
  const { mutate, data, error } = useRowsBehind(dashboardId);
  useEffect(() => {
    mutate({ chartId: selection.chartId, range, filters: selection.filters });
  }, [mutate, selection, range]);
  return (
    <Modal
      wide
      title={selectionLabel(selection)}
      description={
        data?.truncated
          ? `The first ${data.rows.length.toLocaleString()} rows behind this value.`
          : "The rows behind this value."
      }
      onClose={onClose}
    >
      {error ? <ErrorNote error={error} /> : null}
      {data ? <ResultsTable columns={data.columns} rows={data.rows} truncated={false} /> : null}
      {!data && !error ? <Skeleton lines={6} /> : null}
    </Modal>
  );
}
