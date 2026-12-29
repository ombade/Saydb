import { useOutletContext } from "react-router";

import { useIsAdmin } from "@/auth/session";
import { GlossaryTerms } from "@/connections/GlossaryTerms";
import type { ConnectionDetail } from "@/connections/queries";
import { VerifiedQueries } from "@/connections/VerifiedQueries";

export function GlossaryPage() {
  const connection = useOutletContext<ConnectionDetail>();
  const admin = useIsAdmin();
  return (
    <div className="flex flex-col gap-12">
      <GlossaryTerms connectionId={connection.id} editable={admin} />
      {admin ? <VerifiedQueries connectionId={connection.id} dialect={connection.dialect} /> : null}
    </div>
  );
}
