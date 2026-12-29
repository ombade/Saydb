import { useRef, useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { DashboardCard } from "@/dashboards/builder/DashboardCard";
import { DeleteDialog } from "@/dashboards/builder/DeleteDialog";
import { useDashboards } from "@/dashboards/queries";
import type { DashboardSummary } from "@/dashboards/types";

const SEARCH_ABOVE = 8;

function matches(dashboard: DashboardSummary, search: string): boolean {
  const words = `${dashboard.title} ${dashboard.connection_name} ${dashboard.owner_name}`;
  return words.toLowerCase().includes(search.trim().toLowerCase());
}

/** The caller's own dashboards, then the ones others shared. */
export function DashboardList() {
  const dashboards = useDashboards();
  const [search, setSearch] = useState("");
  const [doomed, setDoomed] = useState<DashboardSummary | null>(null);
  const top = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const all = dashboards.data ?? [];
  const searchable = all.length > SEARCH_ABOVE;
  const found = searchable ? all.filter((dashboard) => matches(dashboard, search)) : all;
  const mine = found.filter((dashboard) => dashboard.mine);
  const shared = found.filter((dashboard) => !dashboard.mine);
  const ask = (dashboard: DashboardSummary, from: HTMLElement | null) => {
    opener.current = from;
    setDoomed(dashboard);
  };
  return (
    <div className="flex flex-col gap-8">
      <section aria-labelledby="own-dashboards" className="flex flex-col gap-4">
        <div className="flex min-h-9 flex-wrap items-center justify-between gap-3">
          <h2 ref={top} id="own-dashboards" tabIndex={-1} className="text-lg font-semibold outline-none">
            Your dashboards
          </h2>
          {searchable ? (
            <Input
              type="search"
              aria-label="Search dashboards"
              placeholder="Search dashboards"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
              }}
              className="sm:w-64"
            />
          ) : null}
        </div>
        {dashboards.isPending ? <Skeleton /> : null}
        {dashboards.error ? <ErrorNote error={dashboards.error} /> : null}
        {dashboards.data && all.length === 0 ? (
          <EmptyState mood="happy" title="No dashboards yet.">
            Tell me above what you want to see, and your first one will live here.
          </EmptyState>
        ) : null}
        {searchable ? (
          <p role="status" className={found.length > 0 ? "sr-only" : "text-sm text-muted-foreground"}>
            {found.length === 0 ? "No dashboard matches." : `${found.length} dashboards`}
          </p>
        ) : null}
        {mine.length === 0 && shared.length > 0 && search === "" ? (
          <p className="text-sm text-muted-foreground">You haven't made one yet. Copy a shared one, or describe your own above.</p>
        ) : null}
        <Cards dashboards={mine} onDelete={ask} />
      </section>
      {shared.length > 0 ? (
        <section aria-labelledby="shared-dashboards" className="flex flex-col gap-4">
          <h2 id="shared-dashboards" className="text-lg font-semibold">
            Shared with the workspace
          </h2>
          <Cards dashboards={shared} onDelete={ask} />
        </section>
      ) : null}
      <DeleteDialog
        dashboard={doomed}
        // The button is gone once its card is deleted.
        returnFocus={() => (opener.current?.isConnected ? opener.current : top.current)}
        onClose={() => {
          setDoomed(null);
        }}
      />
    </div>
  );
}

function Cards({
  dashboards,
  onDelete,
}: {
  dashboards: DashboardSummary[];
  onDelete: (dashboard: DashboardSummary, opener: HTMLElement | null) => void;
}) {
  return dashboards.length === 0 ? null : (
    <ul className="cascade grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {dashboards.map((dashboard) => (
        <li key={dashboard.id}>
          <DashboardCard
            dashboard={dashboard}
            onDelete={(opener) => {
              onDelete(dashboard, opener);
            }}
          />
        </li>
      ))}
    </ul>
  );
}
