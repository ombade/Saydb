import { ArrowRight, LayoutDashboard, Sparkles } from "lucide-react";
import { type SyntheticEvent, useRef } from "react";
import { Link, useNavigate } from "react-router";

import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { Connection } from "@/connections/queries";
import { useConnections } from "@/connections/queries";
import { PlanningError } from "@/dashboards/builder/PlanningError";
import { StepHeading } from "@/dashboards/builder/StepHeading";
import { type BuildState, MAX_REQUEST } from "@/dashboards/builder/useBuild";
import { useCreateDashboard } from "@/dashboards/queries";

const EXAMPLES = [
  "Build a dashboard for the CEO with an overview of sales",
  "Show how our customers changed over the last 12 months",
  "Compare our best and worst sellers by category",
];

const isRead = (connection: Connection) => Boolean(connection.active_version);
/** Filters are written into a chart's SQL, and MongoDB has none. */
const isSql = (connection: Connection) => connection.dialect !== "mongodb";

/** Where a dashboard starts: a request in plain words and the database it is about. */
export function RequestStep({ build }: { build: BuildState }) {
  const connections = useConnections();
  const all = connections.data ?? [];
  const readable = all.filter((connection) => isRead(connection) && isSql(connection));
  const target = readable.find(({ id }) => id === build.connectionId) ?? readable[0];
  return (
    <>
      <StepHeading title="What do you want to see?" takeFocus={build.moved}>
        <p>Say it in your own words. I'll plan the charts and you check them first.</p>
      </StepHeading>
      {connections.isPending ? <Skeleton lines={2} /> : null}
      {connections.error ? <ErrorNote error={connections.error} /> : null}
      {target ? <RequestForm build={build} connections={all} target={target} /> : null}
      {connections.data && !target ? <NothingToRead connections={all} /> : null}
    </>
  );
}

function RequestForm({
  build,
  connections,
  target,
}: {
  build: BuildState;
  connections: Connection[];
  target: Connection;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const empty = build.request.trim() === "";
  const submit = () => {
    if (!empty) {
      build.submitRequest(target.id);
    }
  };
  return (
    <div className="flex flex-col gap-4">
      {build.error ? <PlanningError error={build.error} onRetry={submit} /> : null}
      <form
        onSubmit={(event: SyntheticEvent<HTMLFormElement>) => {
          event.preventDefault();
          submit();
        }}
        className="flex flex-col gap-1 rounded-2xl border border-input bg-card p-2 shadow-lg shadow-black/5 transition duration-150 focus-within:border-primary focus-within:ring-4 focus-within:ring-primary/15 hover:border-border-strong"
      >
        <textarea
          ref={box}
          aria-label="What the dashboard should show"
          value={build.request}
          rows={3}
          maxLength={MAX_REQUEST}
          placeholder="An overview of sales for the CEO: revenue, best sellers, how the stores compare…"
          onChange={(event) => {
            build.patch({ request: event.target.value });
          }}
          onKeyDown={(event) => {
            // While an input method is composing a character, Enter picks it.
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              submit();
            }
          }}
          className="field-sizing-content max-h-72 min-h-24 w-full resize-none bg-transparent px-3 py-2.5 text-base focus-visible:ring-0"
        />
        <div className="flex flex-wrap items-center gap-2 pl-1">
          <select
            aria-label="Database"
            value={target.id}
            onChange={(event) => {
              build.patch({ connectionId: event.target.value });
            }}
            className="h-9 min-w-0 flex-1 rounded-md border border-border bg-muted px-2 text-sm sm:max-w-64 sm:flex-none"
          >
            {connections.map((connection) => (
              <option key={connection.id} value={connection.id} disabled={!isRead(connection) || !isSql(connection)}>
                {connection.name}
                {whyNot(connection)}
              </option>
            ))}
          </select>
          <Button type="submit" className="group ml-auto" disabled={empty}>
            <Sparkles aria-hidden />
            Plan it
            <ArrowRight aria-hidden className="transition-transform group-hover:translate-x-0.5" />
          </Button>
        </div>
      </form>
      <ul aria-label="Examples" className="cascade flex flex-wrap gap-2">
        {EXAMPLES.map((example) => (
          <li key={example}>
            <button
              type="button"
              onClick={() => {
                build.patch({ request: example });
                box.current?.focus();
              }}
              className="rounded-2xl border border-border bg-card px-3 py-1.5 text-left text-sm outline-none transition duration-150 hover:-translate-y-0.5 hover:border-primary hover:text-primary focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.98]"
            >
              {example}
            </button>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <p className="text-xs text-muted-foreground">
          Building one uses one or two questions of the daily limit.
        </p>
        <StartEmpty connectionId={target.id} />
      </div>
    </div>
  );
}

function whyNot(connection: Connection): string {
  if (!isSql(connection)) {
    return " (no dashboards on MongoDB yet)";
  }
  return isRead(connection) ? "" : " (tables not read yet)";
}

function StartEmpty({ connectionId }: { connectionId: string }) {
  const create = useCreateDashboard();
  const navigate = useNavigate();
  return (
    <div className="flex flex-col gap-2">
      <Button
        variant="ghost"
        size="sm"
        loading={create.isPending}
        onClick={() => {
          create.mutate(
            { connection_id: connectionId, title: "New dashboard", charts: [], request: "" },
            { onSuccess: (made) => void navigate(`/dashboards/${made.id}`) },
          );
        }}
      >
        <LayoutDashboard aria-hidden />
        Start with an empty one
      </Button>
      {create.error ? <ErrorNote error={create.error} /> : null}
    </div>
  );
}

/** No database at all, or none whose tables have been read. */
function NothingToRead({ connections }: { connections: Connection[] }) {
  const admin = useIsAdmin();
  const unread = connections.find(isSql);
  if (unread) {
    return (
      <div className="flex flex-col items-start gap-3">
        <p>I haven't read the tables of {unread.name} yet, so I can't plan charts from it.</p>
        <Button asChild>
          <Link to={`/c/${unread.id}/schema`}>Open its Schema tab</Link>
        </Button>
      </div>
    );
  }
  return (
    <div className="flex flex-col items-start gap-3">
      <p>
        A dashboard needs a SQL database, and none is connected yet.
        {admin ? "" : " An admin of this workspace can connect one."}
      </p>
      {admin ? (
        <Button asChild>
          <Link to="/">Go to connections</Link>
        </Button>
      ) : null}
    </div>
  );
}
