import { useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router";

import { type Info, useConnectSample, useInfo } from "@/api/info";
import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useConnections } from "@/connections/queries";

export function ConnectionsPage() {
  const connections = useConnections();
  const admin = useIsAdmin();
  const info = useInfo();
  const empty = connections.data?.length === 0;
  return (
    <section>
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Connections</h1>
        {admin && info.connect_own_database ? (
          <Button asChild>
            <Link to="/connections/new">Connect a database</Link>
          </Button>
        ) : null}
      </div>
      {connections.isPending ? (
        <Skeleton />
      ) : null}
      {connections.error ? <ErrorNote error={connections.error} /> : null}
      {empty && admin && info.mode === "demo" ? <SampleConnector info={info} /> : null}
      {empty && !(admin && info.mode === "demo") ? (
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

/** A demo workspace with no connection gets the sample at once, then the visitor goes to its
 * Ask tab, which shows the schema being read. The button is there if that failed (a limit
 * reached, say) or after the sample was removed. */
function SampleConnector({ info }: { info: Info }) {
  const connect = useConnectSample();
  const navigate = useNavigate();
  const tried = useRef(false);
  const start = () => {
    connect.mutate(undefined, {
      onSuccess: (connection) => {
        void navigate(`/c/${connection.id}`);
      },
    });
  };
  useEffect(() => {
    // Once per visit: React runs effects twice in development, and a failure shouldn't loop.
    if (!tried.current) {
      tried.current = true;
      start();
    }
  });
  return (
    <div className="mt-4 flex flex-col items-start gap-3 text-sm">
      {connect.isPending ? <p>Connecting {info.sample_name}…</p> : null}
      {connect.error ? <ErrorNote error={connect.error} /> : null}
      {connect.isError ? (
        <Button onClick={start}>Connect {info.sample_name}</Button>
      ) : null}
    </div>
  );
}
