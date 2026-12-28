import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useSchema } from "@/connections/knowledge";
import { useConnections } from "@/connections/queries";
import { type MemberTables, useGrant, usePermissions } from "@/members/queries";

/** Which tables each analyst may ask about, per connection. Admins see every table; an analyst
 * sees none until granted (LLD 15). */
export function TablePermissions() {
  const connections = useConnections();
  const [chosen, setChosen] = useState<string | null>(null);
  const connectionId = chosen ?? connections.data?.[0]?.id ?? null;
  const connection = connections.data?.find((item) => item.id === connectionId);
  return (
    <section aria-labelledby="table-permissions" className="flex flex-col gap-3">
      <h2 id="table-permissions" className="font-medium">
        Table permissions
      </h2>
      {connections.data?.length === 0 ? (
        <p className="text-sm text-muted-foreground">Connect a database first.</p>
      ) : null}
      {connections.data && connections.data.length > 0 ? (
        <div className="flex items-center gap-2 text-sm">
          <label htmlFor="permissions-connection">Connection</label>
          <select
            id="permissions-connection"
            className="rounded-md border border-input bg-background px-2 py-1"
            value={connectionId ?? ""}
            onChange={(event) => {
              setChosen(event.target.value);
            }}
          >
            {connections.data.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      {connection && connection.active_version === null ? (
        <p className="text-sm text-muted-foreground">Read this connection's schema first.</p>
      ) : null}
      {connection?.active_version ? <Grants connectionId={connection.id} /> : null}
    </section>
  );
}

function Grants({ connectionId }: { connectionId: string }) {
  const permissions = usePermissions(connectionId);
  const schema = useSchema(connectionId, true);
  if (permissions.isError) {
    return <ErrorNote error={permissions.error} />;
  }
  if (schema.isError) {
    return <ErrorNote error={schema.error} />;
  }
  if (!permissions.data || !schema.data) {
    return <Skeleton />;
  }
  const analysts = permissions.data.members.filter((member) => member.tables !== null);
  if (analysts.length === 0) {
    return <p className="text-sm text-muted-foreground">No analysts yet; admins see every table.</p>;
  }
  const tables = schema.data.tables.map((table) => table.ref);
  return (
    <div className="flex flex-col gap-4">
      {analysts.map((member) => (
        <AnalystTables key={member.user_id} connectionId={connectionId} member={member} tables={tables} />
      ))}
    </div>
  );
}

function AnalystTables({
  connectionId,
  member,
  tables,
}: {
  connectionId: string;
  member: MemberTables;
  tables: string[];
}) {
  const [picked, setPicked] = useState(() => new Set(member.tables ?? []));
  const grant = useGrant(connectionId);
  const name = member.name ?? member.user_id;
  const toggle = (table: string) => {
    const next = new Set(picked);
    if (next.has(table)) {
      next.delete(table);
    } else {
      next.add(table);
    }
    setPicked(next);
  };
  return (
    <fieldset className="rounded-md border border-border bg-card p-3 text-sm">
      <legend className="px-1 font-medium">{name}</legend>
      <div className="grid grid-cols-2 gap-1 md:grid-cols-3">
        {tables.map((table) => (
          <label key={table} className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={picked.has(table)}
              onChange={() => {
                toggle(table);
              }}
            />
            {table}
          </label>
        ))}
      </div>
      <div className="mt-2 flex items-center gap-2">
        <Button
          size="sm"
          disabled={grant.isPending}
          onClick={() => {
            grant.mutate({ userId: member.user_id, tables: [...picked].sort() });
          }}
        >
          Save tables for {name}
        </Button>
        {grant.isSuccess ? <span className="text-xs text-muted-foreground">Saved.</span> : null}
      </div>
      {grant.isError ? <ErrorNote error={grant.error} /> : null}
    </fieldset>
  );
}
