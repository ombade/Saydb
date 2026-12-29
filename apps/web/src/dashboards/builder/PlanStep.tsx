import { ArrowLeft, Hammer, Plus } from "lucide-react";
import { type ReactNode, type SyntheticEvent, useId, useRef } from "react";
import { useNavigate } from "react-router";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useConnections } from "@/connections/queries";
import { arrange } from "@/dashboards/builder/layout";
import { chartKeys, PlannedCharts } from "@/dashboards/builder/PlannedCharts";
import { PlanningError } from "@/dashboards/builder/PlanningError";
import { StepHeading } from "@/dashboards/builder/StepHeading";
import type { BuildState } from "@/dashboards/builder/useBuild";
import { PERIODS } from "@/dashboards/period";
import { useCreateDashboard } from "@/dashboards/queries";
import type { DashboardPlan } from "@/dashboards/types";
import { celebrate } from "@/play/motion";

const MAX_TITLE = 120;

/** What will be built, to change before any query runs. */
export function PlanStep({ build, plan }: { build: BuildState; plan: DashboardPlan }) {
  const create = useCreateDashboard();
  const navigate = useNavigate();
  const buildButton = useRef<HTMLButtonElement>(null);
  const connectionId = build.asked?.connectionId ?? "";
  const dialect = useConnections().data?.find(({ id }) => id === connectionId)?.dialect;
  const title = build.title ?? plan.title;
  const period = build.period ?? plan.period;
  const keys = chartKeys(plan.charts);
  const ticked = plan.charts.filter((_, index) => !build.unticked.includes(keys[index] ?? ""));
  const ready = ticked.length > 0 && title.trim() !== "";
  const make = () => {
    create.mutate(
      {
        connection_id: connectionId,
        title: title.trim(),
        request: build.planned,
        range: { preset: period },
        charts: arrange(ticked),
      },
      {
        onSuccess: (made) => {
          if (buildButton.current) {
            celebrate(buildButton.current);
          }
          void navigate(`/dashboards/${made.id}`);
        },
      },
    );
  };
  return (
    <>
      <StepHeading title="Here's my plan" mood={plan.charts.length > 0 ? "happy" : "puzzled"} takeFocus>
        <p>Untick what you don't need. Nothing runs until you press Build.</p>
      </StepHeading>
      {build.error ? <PlanningError error={build.error} onRetry={build.addChart} /> : null}
      <div className="grid gap-4 sm:grid-cols-[1fr_14rem]">
        <Labelled label="Title">
          {(id) => (
            <Input
              id={id}
              value={title}
              maxLength={MAX_TITLE}
              onChange={(event) => {
                build.patch({ title: event.target.value });
              }}
            />
          )}
        </Labelled>
        <Labelled label="Period">
          {(id) => (
            <select
              id={id}
              value={period}
              onChange={(event) => {
                const next = PERIODS.find(({ preset }) => preset === event.target.value);
                build.patch({ period: next?.preset ?? null });
              }}
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
            >
              {PERIODS.map(({ preset, label }) => (
                <option key={preset} value={preset}>
                  {label}
                </option>
              ))}
            </select>
          )}
        </Labelled>
      </div>
      <section aria-labelledby="planned" className="flex flex-col gap-3">
        <div className="flex items-baseline justify-between gap-3">
          <h2 id="planned" className="text-lg font-semibold">
            Charts
          </h2>
          <p role="status" className="text-sm text-muted-foreground">
            {ticked.length} of {plan.charts.length} picked
          </p>
        </div>
        {plan.charts.length === 0 ? (
          <p className="text-sm">
            I couldn't plan a chart for this. Ask for one below, or go back and say it differently.
          </p>
        ) : null}
        <PlannedCharts
          charts={plan.charts}
          unticked={build.unticked}
          dialect={dialect}
          onChange={(unticked) => {
            build.patch({ unticked });
          }}
        />
        <AddWish build={build} />
      </section>
      <Notes title="Left out" items={plan.left_out.map((chart) => `${chart.title}: ${chart.reason}`)} />
      <Notes title="Assumed" items={plan.assumptions} />
      {create.error ? <PlanningError error={create.error} onRetry={make} /> : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button ref={buildButton} loading={create.isPending} disabled={!ready} onClick={make}>
          {create.isPending ? null : <Hammer aria-hidden />}
          Build {ticked.length} {ticked.length === 1 ? "chart" : "charts"}
        </Button>
        <Button variant="ghost" disabled={create.isPending} onClick={build.back}>
          <ArrowLeft aria-hidden />
          Back
        </Button>
        {ready ? null : (
          <p className="text-sm text-muted-foreground">
            {ticked.length === 0 ? "Tick at least one chart." : "Give it a title first."}
          </p>
        )}
      </div>
    </>
  );
}

/** One more chart in words. It makes a new plan, so it uses a question. */
function AddWish({ build }: { build: BuildState }) {
  const full = build.wishRoom === 0;
  return (
    <form
      onSubmit={(event: SyntheticEvent<HTMLFormElement>) => {
        event.preventDefault();
        if (build.wish.trim() !== "" && !full) {
          build.addChart();
        }
      }}
      className="flex flex-wrap items-end gap-2 rounded-xl border border-dashed border-border-strong p-3"
    >
      <div className="min-w-0 flex-1 basis-60">
        <Labelled label="Add a chart">
          {(id) => (
            <Input
              id={id}
              value={build.wish}
              maxLength={build.wishRoom}
              disabled={full}
              placeholder={full ? "The request is as long as it can be" : "Top 10 customers by spending"}
              onChange={(event) => {
                build.patch({ wish: event.target.value });
              }}
            />
          )}
        </Labelled>
      </div>
      <Button type="submit" variant="secondary" disabled={full || build.wish.trim() === ""}>
        <Plus aria-hidden />
        Plan again with it
      </Button>
    </form>
  );
}

function Labelled({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      {children(id)}
    </div>
  );
}

function Notes({ title, items }: { title: string; items: string[] }) {
  return items.length === 0 ? null : (
    <section className="text-sm text-muted-foreground">
      <h2 className="font-medium text-foreground">{title}</h2>
      <ul className="mt-1 list-disc pl-5">
        {items.map((item, index) => (
          <li key={index}>{item}</li>
        ))}
      </ul>
    </section>
  );
}
