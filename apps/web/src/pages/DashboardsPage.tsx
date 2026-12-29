import { BuildPanel } from "@/dashboards/builder/BuildPanel";
import { DashboardList } from "@/dashboards/builder/DashboardList";
import { useBuild } from "@/dashboards/builder/useBuild";

/** The dashboards someone made or was shown, and the box that builds a new one. */
export function DashboardsPage() {
  const build = useBuild();
  const starting = build.step === "request" && !build.waiting;
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-10">
      <BuildPanel build={build} />
      {starting ? <DashboardList /> : null}
    </div>
  );
}
