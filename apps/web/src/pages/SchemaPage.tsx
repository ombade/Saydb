import { useOutletContext } from "react-router";

import { useIsAdmin } from "@/auth/session";
import { IngestionPanel } from "@/connections/IngestionPanel";
import { PrivilegeReport } from "@/connections/PrivilegeReport";
import type { ConnectionDetail } from "@/connections/queries";

export function SchemaPage() {
  const connection = useOutletContext<ConnectionDetail>();
  const admin = useIsAdmin();
  return (
    <div className="flex flex-col gap-6">
      {admin ? <IngestionPanel connection={connection} /> : null}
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
