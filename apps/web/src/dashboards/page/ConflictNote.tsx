import { useNavigate } from "react-router";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { useCreateDashboard, useDashboard } from "@/dashboards/queries";
import type { Contents, Dashboard } from "@/dashboards/types";

/** Someone else saved first. Nothing is written until the person picks one of the two. */
export function ConflictNote({
  dashboard,
  contents,
  onLoad,
}: {
  dashboard: Dashboard;
  contents: Contents;
  onLoad: (theirs: Dashboard) => void;
}) {
  const navigate = useNavigate();
  const theirs = useDashboard(dashboard.id);
  const create = useCreateDashboard();
  const load = async () => {
    const { data, isError } = await theirs.refetch();
    if (data && !isError) {
      onLoad(data);
    }
  };
  const saveCopy = async () => {
    try {
      const made = await create.mutateAsync({
        ...contents,
        title: `Copy of ${contents.title}`.slice(0, 120),
        connection_id: dashboard.connection_id,
        request: dashboard.request,
      });
      await navigate(`/dashboards/${made.id}`);
    } catch {
      // shown below as create.error
    }
  };
  const error = create.error ?? theirs.error;
  return (
    <section
      role="alert"
      className="flex flex-col gap-3 rounded-xl border border-warning/40 bg-warning/10 p-4 text-sm print:hidden"
    >
      <div>
        <p className="font-medium">Someone else changed this dashboard</p>
        <p className="text-muted-foreground">
          Your latest changes aren't saved. Load their version and lose yours, or keep yours as a
          separate dashboard.
        </p>
      </div>
      {error ? <ErrorNote error={error} /> : null}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" loading={theirs.isFetching} onClick={() => void load()}>
          Load their version
        </Button>
        <Button
          size="sm"
          variant="secondary"
          loading={create.isPending}
          onClick={() => void saveCopy()}
        >
          Save mine as a copy
        </Button>
      </div>
    </section>
  );
}
