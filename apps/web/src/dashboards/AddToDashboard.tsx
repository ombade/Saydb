import { type SyntheticEvent, useCallback, useId, useState } from "react";

import { guessShape } from "@/charts/fit";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { type NewChart, useAddChart } from "@/dashboards/builder/addChart";
import { AddedNotice } from "@/dashboards/builder/AddedNotice";
import { KINDS } from "@/dashboards/builder/kinds";
import { newChartId, sizeOf } from "@/dashboards/builder/layout";
import { Modal } from "@/dashboards/builder/Modal";
import { useCreateDashboard, useDashboards } from "@/dashboards/queries";
import { type Dashboard, type DashboardSummary, MAX_CHARTS } from "@/dashboards/types";

const NEW = "new";
const MAX_TITLE = 120;

interface Answer {
  connectionId: string;
  title: string;
  sql: string;
  columns: string[];
  rows: unknown[][];
}

/** The dialog that puts an answer from Ask, or a result of the SQL editor, on a dashboard, new or existing. */
export function AddToDashboard({
  open,
  onOpenChange,
  ...answer
}: Answer & {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [added, setAdded] = useState<Dashboard | null>(null);
  const dismiss = useCallback(() => {
    setAdded(null);
  }, []);
  return (
    <>
      <Modal
        open={open}
        onOpenChange={onOpenChange}
        title="Add to a dashboard"
        description="It keeps the query, not the rows, so the chart is always read fresh."
      >
        <AddForm
          answer={answer}
          onAdded={(dashboard) => {
            setAdded(dashboard);
            onOpenChange(false);
          }}
        />
      </Modal>
      {open || added ? <AddedNotice dashboard={added} onClose={dismiss} /> : null}
    </>
  );
}

function AddForm({ answer, onAdded }: { answer: Answer; onAdded: (dashboard: Dashboard) => void }) {
  const id = useId();
  const dashboards = useDashboards();
  const create = useCreateDashboard();
  const add = useAddChart();
  const [chosen, setChosen] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [title, setTitle] = useState(answer.title.trim().slice(0, MAX_TITLE));
  const possible = (dashboards.data ?? []).filter(
    (dashboard) => dashboard.connection_id === answer.connectionId && dashboard.can_edit,
  );
  const target = chosen ?? possible.find((dashboard) => !isFull(dashboard))?.id ?? NEW;
  const shape = guessShape(answer.columns, answer.rows);
  const { article, name: kind, Icon } = KINDS[shape.kind];
  const error = add.error ?? create.error;
  const ready = title.trim() !== "" && (target !== NEW || name.trim() !== "");

  const save = () => {
    const chart: NewChart = {
      ...shape,
      ...sizeOf(shape.kind),
      title: title.trim(),
      sql: answer.sql,
      date_column: null,
      format: "number",
    };
    create.reset();
    add.reset();
    if (target === NEW) {
      create.mutate(
        {
          connection_id: answer.connectionId,
          title: name.trim(),
          request: "",
          charts: [{ ...chart, id: newChartId([]) }],
        },
        { onSuccess: onAdded },
      );
    } else {
      add.mutate({ dashboardId: target, chart }, { onSuccess: onAdded });
    }
  };

  if (dashboards.isPending) {
    return <Skeleton lines={2} />;
  }
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event: SyntheticEvent<HTMLFormElement>) => {
        // The dialog is a portal, but React still passes its events to the page around it.
        event.stopPropagation();
        event.preventDefault();
        if (ready) {
          save();
        }
      }}
    >
      {dashboards.error ? <ErrorNote error={dashboards.error} /> : null}
      <div className="flex flex-col gap-1.5">
        <label htmlFor={`${id}-target`} className="font-medium">
          Dashboard
        </label>
        <select
          id={`${id}-target`}
          value={target}
          onChange={(event) => {
            setChosen(event.target.value);
          }}
          className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
        >
          {possible.map((dashboard) => (
            <option key={dashboard.id} value={dashboard.id} disabled={isFull(dashboard)}>
              {optionText(dashboard)}
            </option>
          ))}
          <option value={NEW}>New dashboard</option>
        </select>
        {possible.some(isFull) ? (
          <p className="text-xs text-muted-foreground">A dashboard holds at most {MAX_CHARTS} charts.</p>
        ) : null}
      </div>
      {target === NEW ? (
        <div className="flex animate-enter flex-col gap-1.5">
          <label htmlFor={`${id}-name`} className="font-medium">
            Name of the new dashboard
          </label>
          <Input
            id={`${id}-name`}
            value={name}
            maxLength={MAX_TITLE}
            placeholder="Sales overview"
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        </div>
      ) : null}
      <div className="flex flex-col gap-1.5">
        <label htmlFor={`${id}-title`} className="font-medium">
          Title of the chart
        </label>
        <Input
          id={`${id}-title`}
          value={title}
          maxLength={MAX_TITLE}
          onChange={(event) => {
            setTitle(event.target.value);
          }}
        />
      </div>
      <div className="flex items-center gap-3 rounded-xl bg-muted p-3">
        <span aria-hidden className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <Icon className="size-4" />
        </span>
        <div>
          <p className="font-medium">
            As {article} {kind}
          </p>
          <p className="text-xs text-muted-foreground">The dashboard's period doesn't change this chart.</p>
        </div>
      </div>
      {error ? <ErrorNote error={error} /> : null}
      <Button type="submit" className="self-end" disabled={!ready} loading={add.isPending || create.isPending}>
        {error ? "Try again" : "Add"}
      </Button>
    </form>
  );
}

const isFull = (dashboard: DashboardSummary) => dashboard.chart_count >= MAX_CHARTS;

function optionText(dashboard: DashboardSummary): string {
  const maker = dashboard.mine ? "" : ` (by ${dashboard.owner_name})`;
  return `${dashboard.title}${maker}${isFull(dashboard) ? ", full" : ""}`;
}
