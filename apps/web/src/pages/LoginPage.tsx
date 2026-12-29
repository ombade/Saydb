import { type SyntheticEvent, useState } from "react";
import { Link, Navigate } from "react-router";

import { keptInvite } from "@/auth/invite";
import { useMe, useTestSignIn } from "@/auth/session";
import { DemoBanner } from "@/components/DemoBanner";
import { Button } from "@/components/ui/button";
import { WorkedExample } from "@/home/WorkedExample";
import { Mascot } from "@/play/Mascot";

// The test sign-in form is built in only when VITE_TEST_LOGIN is "true" (local runs and the
// end-to-end tests); the API refuses it anyway unless DBSAY_API_TEST_LOGIN is on.
const TEST_LOGIN = import.meta.env.VITE_TEST_LOGIN === "true";

export function LoginPage() {
  const me = useMe();
  if (me.data) {
    return <Navigate to={keptInvite() ? "/join" : "/"} replace />;
  }
  return (
    <div className="flex min-h-screen flex-col">
      <DemoBanner />
      <main className="glow grid flex-1 items-center justify-items-center gap-8 p-6 lg:grid-cols-2 lg:px-16">
        <div className="cascade flex w-full max-w-sm flex-col gap-6 rounded-2xl border border-border bg-card p-8 shadow-xl shadow-black/10">
          <Mascot className="size-28 self-center" />
          <div className="text-center">
            <h1 className="text-3xl font-semibold tracking-tight">dbsay</h1>
            <p className="mt-2 text-muted-foreground">Ask your database questions in plain English.</p>
          </div>
          <Button asChild>
            {/* A full page load: the API redirects to GitHub and back, then sets the cookie. */}
            <a href="/api/v1/auth/github/start">Sign in with GitHub</a>
          </Button>
          {TEST_LOGIN ? <TestSignIn /> : null}
          <Link to="/" className="self-center text-sm text-muted-foreground underline underline-offset-4">
            What is dbsay?
          </Link>
        </div>
        <div className="hidden w-full max-w-xl lg:block">
          <WorkedExample />
        </div>
      </main>
    </div>
  );
}

function TestSignIn() {
  const [login, setLogin] = useState("local-admin");
  const signIn = useTestSignIn();
  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    signIn.mutate({ github_id: githubIdFor(login), login });
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-2 border-t border-border pt-6">
      <label htmlFor="test-login" className="text-sm font-medium">
        Test sign-in (local only)
      </label>
      <input
        id="test-login"
        value={login}
        onChange={(event) => {
          setLogin(event.target.value);
        }}
        className="h-9 rounded-md border border-input bg-background px-3 text-sm"
      />
      <Button type="submit" variant="secondary" disabled={signIn.isPending || login === ""}>
        Sign in as {login || "…"}
      </Button>
      {signIn.isError ? (
        <p role="alert" className="text-sm text-destructive">
          {signIn.error.message}
        </p>
      ) : null}
    </form>
  );
}

/** The same name always gives the same id, so a test user keeps their workspace. */
export function githubIdFor(login: string): number {
  let hash = 0;
  for (const character of login) {
    hash = (hash * 31 + character.charCodeAt(0)) % 1_000_000_000;
  }
  return 1_000_000_000 + hash;
}
