import { useEffect } from "react";
import { Link, Navigate, useNavigate } from "react-router";

import { ApiError } from "@/api/client";
import { forgetInvite, keepInvite, keptInvite } from "@/auth/invite";
import { useMe } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { useAcceptInvite } from "@/members/queries";

/** `/join#<token>`: outside RequireSignIn, so a signed-out person keeps the token while they
 * sign in. Joining needs a click; opening the link alone changes nothing. */
export function JoinPage() {
  const me = useMe();
  const accept = useAcceptInvite();
  const navigate = useNavigate();
  const fromLink = window.location.hash.slice(1);
  const token = fromLink || keptInvite();

  useEffect(() => {
    if (fromLink) {
      keepInvite(fromLink);
      // Take the token out of the address bar and the history.
      window.history.replaceState(null, "", window.location.pathname);
    }
  }, [fromLink]);

  if (!token) {
    return <Navigate to="/" replace />;
  }
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-4 px-6">
      <h1 className="text-xl font-semibold">Join a workspace</h1>
      {me.data === null ? (
        <>
          <p className="text-sm">Sign in first. You'll come back here to join.</p>
          <Button asChild>
            <Link to="/login">Sign in</Link>
          </Button>
        </>
      ) : null}
      {me.data ? (
        <>
          <p className="text-sm">Someone invited you to their dbsay workspace.</p>
          <Button
            disabled={accept.isPending}
            onClick={() => {
              accept.mutate(token, {
                onSuccess: () => {
                  forgetInvite();
                  void navigate("/", { replace: true });
                },
                onError: (error) => {
                  // Used, expired, wrong, or already a member: trying again won't help.
                  if (error instanceof ApiError && [404, 409].includes(error.status)) {
                    forgetInvite();
                  }
                },
              });
            }}
          >
            Join workspace
          </Button>
          <Button
            variant="ghost"
            onClick={() => {
              forgetInvite();
              void navigate("/", { replace: true });
            }}
          >
            Not now
          </Button>
        </>
      ) : null}
      {accept.isError ? <ErrorNote error={accept.error} /> : null}
    </main>
  );
}
