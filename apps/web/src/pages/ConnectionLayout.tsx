import { NavLink, Outlet, useParams } from "react-router";

import { ErrorNote } from "@/components/ErrorNote";
import { Skeleton } from "@/components/ui/skeleton";
import { useConnection } from "@/connections/queries";
import { cn } from "@/lib/utils";

const TABS = [
  { to: "", label: "Ask", end: true },
  { to: "sql", label: "SQL", end: false },
  { to: "schema", label: "Schema", end: false },
  { to: "glossary", label: "Glossary", end: false },
] as const;

/** One connection: its name and the tabs, with the tab's page below. */
export function ConnectionLayout() {
  const { connectionId = "" } = useParams();
  const connection = useConnection(connectionId);
  if (connection.isPending) {
    return <Skeleton />;
  }
  if (connection.isError) {
    return <ErrorNote error={connection.error} />;
  }
  return (
    <div>
      <div className="flex items-baseline gap-3">
        <h1 className="text-xl font-semibold">{connection.data.name}</h1>
        <span className="text-sm text-muted-foreground">
          {connection.data.dialect}
          {connection.data.server_version ? ` ${connection.data.server_version}` : ""}
        </span>
      </div>
      <nav aria-label="Connection" className="mt-4 flex gap-1 border-b border-border">
        {TABS.map((tab) => (
          <NavLink
            key={tab.label}
            to={tab.to}
            end={tab.end}
            className={({ isActive }) =>
              cn(
                "-mb-px border-b-2 px-3 py-2 text-sm transition-colors duration-150",
                isActive ? "border-primary font-medium" : "border-transparent text-muted-foreground hover:border-border-strong hover:text-foreground",
              )
            }
          >
            {tab.to === "sql" && connection.data.dialect === "mongodb" ? "Query" : tab.label}
          </NavLink>
        ))}
      </nav>
      <div className="mt-6">
        <Outlet context={connection.data} />
      </div>
    </div>
  );
}
