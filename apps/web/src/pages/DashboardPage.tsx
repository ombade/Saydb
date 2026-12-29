import { Link, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Workspace } from "@/dashboards/page/Workspace";
import { useDashboard } from "@/dashboards/queries";

/** One dashboard. */
export function DashboardPage() {
  const { dashboardId = "" } = useParams();
  const { data, error } = useDashboard(dashboardId);
  if (data) {
    return <Workspace key={data.id} dashboard={data} />;
  }
  if (error) {
    const missing = error instanceof ApiError && error.status === 404;
    return (
      <div className="flex flex-col items-start gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">Dashboard</h1>
        {missing ? (
          <p className="text-muted-foreground">
            That dashboard doesn't exist, or isn't shared with you.
          </p>
        ) : (
          <ErrorNote error={error} />
        )}
        <Button asChild variant="secondary">
          <Link to="/dashboards">All dashboards</Link>
        </Button>
      </div>
    );
  }
  return (
    <>
      <h1 className="sr-only">Dashboard</h1>
      <Skeleton lines={6} />
    </>
  );
}
