import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";

import { keptInvite } from "@/auth/invite";
import { useMe } from "@/auth/session";
import { Skeleton } from "@/components/ui/skeleton";
import { IndexPage } from "@/home/IndexPage";

/** Shows its children to a signed-in person. Everyone else gets the index page at `/`, and is
 * sent to /login from any other address. */
export function RequireSignIn({ children }: { children: ReactNode }) {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) {
    return <Skeleton />;
  }
  if (me.isError) {
    return (
      <p role="alert" className="p-8 text-sm text-destructive">
        Can't reach the API: {me.error.message}
      </p>
    );
  }
  if (me.data === null && location.pathname === "/") {
    return <IndexPage />;
  }
  if (me.data === null) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  if (keptInvite()) {
    // Back from GitHub sign-in, which lands on /, with an invite still to accept.
    return <Navigate to="/join" replace />;
  }
  return children;
}
