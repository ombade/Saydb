import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";

export function ConnectionsPage() {
  const connections = useQuery({
    queryKey: ["connections"],
    queryFn: async () => unwrap(await api.GET("/v1/connections")),
  });
  return (
    <section>
      <h1 className="text-xl font-semibold">Connections</h1>
      {connections.isPending ? <p className="mt-4 text-sm text-muted-foreground">Loading…</p> : null}
      {connections.isError ? (
        <p role="alert" className="mt-4 text-sm text-destructive">
          {connections.error.message}
        </p>
      ) : null}
      {connections.data?.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">No databases connected yet.</p>
      ) : null}
      <ul className="mt-4 divide-y divide-border">
        {connections.data?.map((connection) => (
          <li key={connection.id} className="py-3">
            <span className="font-medium">{connection.name}</span>
            <span className="ml-3 text-sm text-muted-foreground">{connection.status}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
