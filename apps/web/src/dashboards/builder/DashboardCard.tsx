import type { CSSProperties } from "react";
import { Link } from "react-router";

import { Badge } from "@/components/ui/badge";
import { CardMenu } from "@/dashboards/builder/CardMenu";
import { CardPicture } from "@/dashboards/builder/CardPicture";
import { changedAgo } from "@/dashboards/builder/changed";
import type { DashboardSummary } from "@/dashboards/types";
import { hueFor } from "@/play/hue";
import { SpotlightCard } from "@/play/SpotlightCard";

export function DashboardCard({
  dashboard,
  onDelete,
}: {
  dashboard: DashboardSummary;
  onDelete: (opener: HTMLElement | null) => void;
}) {
  const { id, title, chart_count: charts } = dashboard;
  return (
    <SpotlightCard
      style={{ "--hue": hueFor(id) } as CSSProperties}
      className="group flex h-full flex-col gap-3"
    >
      <CardPicture id={id} />
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 pt-1 text-base font-semibold wrap-anywhere">
          {/* The link covers the card, so all of it is clickable and there is one link to read. */}
          <Link to={`/dashboards/${id}`} className="after:absolute after:inset-0 after:rounded-lg">
            {title}
          </Link>
        </h3>
        <CardMenu dashboard={dashboard} onDelete={onDelete} />
      </div>
      <p className="-mt-3 text-muted-foreground">
        {dashboard.connection_name}
        {dashboard.mine ? "" : `, by ${dashboard.owner_name}`}
      </p>
      <div className="mt-auto flex flex-wrap items-center gap-2">
        <Badge>
          {charts} {charts === 1 ? "chart" : "charts"}
        </Badge>
        {dashboard.mine && dashboard.shared ? <Badge tone="accent">Shared</Badge> : null}
        <time
          dateTime={dashboard.updated_at}
          title={new Date(dashboard.updated_at).toLocaleString()}
          className="ml-auto text-xs text-muted-foreground"
        >
          Changed {changedAgo(dashboard.updated_at)}
        </time>
      </div>
    </SpotlightCard>
  );
}
