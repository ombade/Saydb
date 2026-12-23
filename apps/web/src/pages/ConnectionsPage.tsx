import { Link } from "react-router";

import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { useConnections } from "@/connections/queries";

export function ConnectionsPage() {
  const connections = useConnections();
  const admin = useIsAdmin();
  return (
    <section>
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Connections</h1>
        {admin ? (
          <Button asChild>
            <Link to="/connections/new">Connect a database</Link>
          </Button>
        ) : null}
      </div>
      {connections.isPending ? (
        <p className="mt-4 text-sm text-muted-foreground">Loading…</p>
      ) : null}
      {connections.error ? <ErrorNote error={connections.error} /> : null}
      {connections.data?.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">No databases connected yet.</p>
      ) : null}
      <ul className="mt-4 divide-y divide-border">
        {connections.data?.map((connection) => (
          <li key={connection.id} className="flex items-center gap-3 py-3">
            <Link to={`/c/${connection.id}`} className="font-medium hover:underline">
              {connection.name}
            </Link>
            <span className="text-sm text-muted-foreground">{connection.dialect}</span>
            {connection.status === "insecure" ? (
              <span className="text-sm text-destructive">read credential can write</span>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
