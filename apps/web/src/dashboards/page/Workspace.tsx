import "@/dashboards/page/page.css";

import { useEffect, useMemo, useState } from "react";

import { ConflictNote } from "@/dashboards/page/ConflictNote";
import { isStored } from "@/dashboards/page/draft";
import { FilterRow } from "@/dashboards/page/FilterRow";
import { Grid } from "@/dashboards/page/Grid";
import { Header } from "@/dashboards/page/Header";
import { sameSelection } from "@/dashboards/page/labels";
import { PageRoot } from "@/dashboards/page/PageRoot";
import { lightOnPaper, printDashboard } from "@/dashboards/page/print";
import { SaveStatus } from "@/dashboards/page/SaveStatus";
import { useDraft } from "@/dashboards/page/useDraft";
import { useFullScreen } from "@/dashboards/page/useFullScreen";
import { useUndoKeys } from "@/dashboards/page/useUndoKeys";
import { WordsBox } from "@/dashboards/page/WordsBox";
import { daysOf } from "@/dashboards/period";
import type { Dashboard, Selection } from "@/dashboards/types";
import { cn } from "@/lib/utils";

/** A clicked value, with the SQL it was clicked in: another query may not have that value. */
interface Clicked {
  selection: Selection;
  sql: string;
  hasRows: boolean;
}

/** An open dashboard: what it holds, what is selected in it, and how it is shown. */
export function Workspace({ dashboard }: { dashboard: Dashboard }) {
  const canEdit = dashboard.can_edit;
  const { draft, change, undo, redo, flush, current, load, stopSaving } = useDraft(dashboard);
  const { title, range, charts } = draft.present;
  const [root, setRoot] = useState<HTMLElement | null>(null);
  const [clicked, setClicked] = useState<Clicked | null>(null);
  const fullScreen = useFullScreen(root);
  const days = useMemo(() => daysOf(range), [range]);
  useUndoKeys(canEdit, undo, redo);
  useEffect(() => lightOnPaper(), []);

  const source = charts.find((chart) => chart.id === clicked?.selection.chartId);
  const active = clicked && source?.sql === clicked.sql ? clicked : null;
  const select = (selection: Selection, hasRows: boolean) => {
    const sql = charts.find((chart) => chart.id === selection.chartId)?.sql ?? "";
    const again = active !== null && sameSelection(active.selection, selection);
    setClicked(again ? null : { selection, sql, hasRows });
  };
  return (
    <PageRoot value={root}>
      <div
        ref={setRoot}
        data-dashboard
        className={cn(
          "flex flex-col gap-4 bg-background",
          fullScreen.active && "h-full overflow-y-auto p-6",
        )}
      >
        <Header
          dashboard={dashboard}
          title={title}
          status={canEdit ? <SaveStatus draft={draft} onRetry={() => void flush()} /> : null}
          history={
            canEdit
              ? {
                  undo: draft.past.length > 0 ? undo : null,
                  redo: draft.future.length > 0 ? redo : null,
                }
              : null
          }
          fullScreen={fullScreen}
          onRename={(next) => {
            change((contents) => ({ ...contents, title: next }));
          }}
          onBeforeCopy={flush}
          onPrint={() => {
            if (root) {
              void printDashboard(root);
            }
          }}
          onDeleted={stopSaving}
        />
        {draft.conflict ? (
          <ConflictNote dashboard={dashboard} contents={draft.present} onLoad={load} />
        ) : null}
        {charts.length === 0 ? <NoCharts canEdit={canEdit} /> : null}
        {canEdit ? (
          <WordsBox
            dashboardId={dashboard.id}
            empty={charts.length === 0}
            canUndo={draft.lastBy === "words"}
            current={current}
            onChange={change}
            onUndo={undo}
          />
        ) : null}
        {charts.length > 0 ? (
          <FilterRow
            dashboardId={dashboard.id}
            range={range}
            days={days}
            selection={active?.selection ?? null}
            hasRows={active?.hasRows ?? false}
            onRange={(next) => {
              change((contents) => ({ ...contents, range: next }));
            }}
            onClear={() => {
              setClicked(null);
            }}
          />
        ) : null}
        <Grid
          dashboardId={dashboard.id}
          connectionId={dashboard.connection_id}
          charts={charts}
          canEdit={canEdit}
          range={days}
          selection={active?.selection ?? null}
          isStored={(chart) => isStored(draft, chart)}
          onChange={change}
          onSelect={select}
        />
      </div>
    </PageRoot>
  );
}

function NoCharts({ canEdit }: { canEdit: boolean }) {
  return (
    <div className="glow rounded-2xl border border-dashed border-border px-6 py-10 text-center text-sm">
      <p className="text-lg font-semibold">{canEdit ? "What would you like to see first?" : "No charts yet"}</p>
      <p className="mt-1 text-muted-foreground">
        {canEdit
          ? "Describe a chart in your own words, and it appears here."
          : "Its maker hasn't added any."}
      </p>
    </div>
  );
}
