import { type ReactNode, useId, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { ChartTable } from "@/charts/ChartTable";
import { ChartView } from "@/charts/ChartView";
import { kindsFor, withKind } from "@/charts/fit";
import { highlight } from "@/charts/highlight";
import { canExportPng, chartToPng } from "@/charts/png";
import { useToast } from "@/components/ui/toast";
import { CardNotes } from "@/dashboards/page/CardNotes";
import { CardOptions } from "@/dashboards/page/CardOptions";
import { ChartProblem } from "@/dashboards/page/ChartProblem";
import { SqlDialog } from "@/dashboards/page/SqlDialog";
import { TitleForm } from "@/dashboards/page/TitleForm";
import { useCardData } from "@/dashboards/page/useCardData";
import type {
  Between,
  ChartData,
  ChartKind,
  ClickedValue,
  Selection,
  StoredChart,
} from "@/dashboards/types";
import { cn } from "@/lib/utils";

const FULL = 12;
/** These have a scale or no marks at all. */
const NO_COLOURS: ChartKind[] = ["number", "table", "heatmap"];

export interface CardChanges {
  change: (id: string, change: Partial<Omit<StoredChart, "id">>) => void;
  duplicate: ((id: string) => void) | null;
  remove: (id: string) => void;
}

/** One chart with its title, what stands out in it, and what it can't show. */
export function ChartCard({
  dashboardId,
  connectionId,
  chart,
  range,
  filters,
  selected,
  stored,
  changes,
  grip,
  onSelect,
}: {
  dashboardId: string;
  connectionId: string;
  chart: StoredChart;
  range: Between | null;
  /** The clicked value of another chart. */
  filters: ClickedValue[];
  /** The clicked value of this one. */
  selected: Selection | null;
  /** False until the API has this chart's SQL. */
  stored: boolean;
  changes: CardChanges | null;
  grip: ReactNode;
  onSelect: (selection: Selection, hasRows: boolean) => void;
}) {
  const titleId = useId();
  const navigate = useNavigate();
  const notify = useToast();
  const picture = useRef<HTMLDivElement>(null);
  const [renaming, setRenaming] = useState(false);
  const [asTable, setAsTable] = useState(false);
  const [showsSql, setShowsSql] = useState(false);
  const { query, before } = useCardData(dashboardId, chart, range, filters, stored);
  const data = query.error ? undefined : query.data;
  const names = data?.columns.map(({ name }) => name) ?? [];
  // A number card already says how much it changed.
  const says = data && chart.kind !== "number" ? highlight(chart, data) : null;
  const sql = data?.sql ?? chart.sql;
  const pick = (selection: Selection) => {
    onSelect(selection, data?.has_rows_behind ?? false);
  };
  const saveImage = async () => {
    const svg = picture.current?.querySelector<SVGSVGElement>("svg[data-chart]");
    if (!svg) {
      notify("There is nothing to save yet", { failed: true });
      return;
    }
    try {
      saveAs(await chartToPng(svg, chart.title), `${chart.title}.png`);
    } catch {
      notify("The browser couldn't make the picture", { failed: true });
    }
  };
  return (
    <article
      aria-labelledby={titleId}
      aria-busy={query.isFetching || undefined}
      className={cn(
        "flex h-full flex-col gap-1 overflow-hidden rounded-xl border bg-card p-3 text-sm transition-[border-color,box-shadow] duration-150",
        selected ? "border-primary/60" : "border-border group-hover/slot:border-border-strong",
      )}
    >
      <header className="flex items-center gap-1">
        {grip}
        {renaming ? (
          <TitleForm
            title={chart.title}
            label="Title of the chart"
            onDone={(title) => {
              setRenaming(false);
              if (title) {
                changes?.change(chart.id, { title });
              }
            }}
          />
        ) : null}
        <h2
          id={titleId}
          title={chart.title}
          className={cn("min-w-0 flex-1 truncate font-medium", renaming && "sr-only")}
        >
          {chart.title}
        </h2>
        <CardOptions
          title={chart.title}
          kinds={data ? otherKinds(chart, data) : []}
          colour={chart.colour ?? 1}
          isFullWidth={chart.width === FULL}
          asTable={asTable}
          edits={
            changes && {
              rename: () => {
                setRenaming(true);
              },
              changeKind: (kind) => {
                changes.change(chart.id, withKind(chart, kind, names, data?.rows ?? []));
              },
              changeColour: NO_COLOURS.includes(chart.kind)
                ? null
                : (colour) => {
                    changes.change(chart.id, { colour });
                  },
              toggleFullWidth: () => {
                changes.change(chart.id, { width: chart.width === FULL ? FULL / 2 : FULL });
              },
              duplicate: changes.duplicate && (() => changes.duplicate?.(chart.id)),
              remove: () => {
                changes.remove(chart.id);
              },
            }
          }
          onToggleTable={
            data && chart.kind !== "table"
              ? () => {
                  setAsTable(!asTable);
                }
              : null
          }
          onShowSql={() => {
            setShowsSql(true);
          }}
          onOpenSql={() => void navigate(`/c/${connectionId}/sql`, { state: { sql } })}
          onSaveImage={data && data.rows.length > 0 && !asTable && canExportPng(chart.kind) ? () => void saveImage() : null}
        />
      </header>
      {says ? (
        <p
          title={says}
          className={cn(
            "text-xs text-muted-foreground",
            chart.height === 1 ? "truncate" : "line-clamp-2",
            query.isPlaceholderData && "opacity-50",
          )}
        >
          {says}
        </p>
      ) : null}
      <div
        ref={picture}
        className={cn(
          "min-h-0 flex-1 transition-opacity duration-200",
          query.isPlaceholderData && "opacity-50",
        )}
      >
        {query.error ? (
          <ChartProblem
            title={chart.title}
            error={query.error}
            retrying={query.isFetching}
            onRetry={() => void query.refetch()}
          />
        ) : null}
        {!data && !query.error ? <Loading /> : null}
        {data && (asTable || chart.kind === "table") ? (
          // The note below the table says that rows are missing, so the table needn't.
          <ChartTable chart={chart} data={{ ...data, truncated: false }} selected={selected} onSelect={pick} />
        ) : null}
        {data && !asTable && chart.kind !== "table" ? (
          <ChartView chart={chart} data={data} before={before} selected={selected} onSelect={pick} />
        ) : null}
      </div>
      {data ? <CardNotes data={data} filters={filters} /> : null}
      {showsSql ? (
        <SqlDialog
          title={chart.title}
          sql={sql}
          connectionId={connectionId}
          onClose={() => {
            setShowsSql(false);
          }}
        />
      ) : null}
    </article>
  );
}

/** What else the chart can be. */
function otherKinds(chart: StoredChart, data: ChartData): ChartKind[] {
  const names = data.columns.map(({ name }) => name);
  return kindsFor(chart, names, data.rows).filter((kind) => kind !== chart.kind);
}

function Loading() {
  return (
    <div className="h-full animate-pulse rounded-lg bg-muted">
      <span className="sr-only">Loading</span>
    </div>
  );
}

function saveAs(file: Blob, name: string): void {
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}
