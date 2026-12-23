import { useOutletContext } from "react-router";

import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { IngestionPanel } from "@/connections/IngestionPanel";
import { useSchema } from "@/connections/knowledge";
import { PrivilegeReport } from "@/connections/PrivilegeReport";
import type { ConnectionDetail } from "@/connections/queries";
import { Relationships } from "@/connections/Relationships";
import { SchemaTables } from "@/connections/SchemaTables";

export function SchemaPage() {
  const connection = useOutletContext<ConnectionDetail>();
  const admin = useIsAdmin();
  const schema = useSchema(connection.id, connection.active_version !== null);
  return (
    <div className="flex flex-col gap-6">
      {admin ? <IngestionPanel connection={connection} /> : null}
      {schema.isError ? <ErrorNote error={schema.error} /> : null}
      {schema.data ? (
        <>
          <SchemaTables
            connectionId={connection.id}
            tables={schema.data.tables}
            editable={admin}
          />
          <Relationships
            connectionId={connection.id}
            relationships={schema.data.relationships}
            editable={admin}
          />
        </>
      ) : null}
      {admin && connection.privileges ? (
        <section aria-labelledby="credential">
          <h2 id="credential" className="mb-2 font-medium">
            Read credential
          </h2>
          <PrivilegeReport privileges={connection.privileges} />
        </section>
      ) : null}
    </div>
  );
}
