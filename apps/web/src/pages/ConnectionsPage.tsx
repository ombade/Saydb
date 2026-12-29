import { ArrowRight, Database, Plus, TriangleAlert } from "lucide-react";
import { type CSSProperties, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { type Info, useConnectSample, useInfo } from "@/api/info";
import { QuestionBox } from "@/ask/QuestionBox";
import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { type Connection, useConnections } from "@/connections/queries";
import { FirstSteps } from "@/home/FirstSteps";
import { hueFor } from "@/play/hue";
import { Mascot } from "@/play/Mascot";
import { SpotlightCard } from "@/play/SpotlightCard";

/** Home: a question box, then the workspace's databases. */
export function ConnectionsPage() {
  const connections = useConnections();
  const admin = useIsAdmin();
  const info = useInfo();
  const all = connections.data ?? [];
  const readable = all.filter((connection) => connection.active_version !== null);
  const empty = connections.data?.length === 0;
  const mayConnect = admin && info.connect_own_database;
  const connect = (
    <Button asChild>
      <Link to="/connections/new">
        <Plus aria-hidden />
        Connect a database
      </Link>
    </Button>
  );
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-10">
      <Welcome readable={readable} />
      {mayConnect && connections.data ? <FirstSteps connections={connections.data} /> : null}
      <section aria-labelledby="connections" className="flex flex-col gap-4">
        <div className="flex min-h-9 items-center justify-between">
          <h2 id="connections" className="text-lg font-semibold">
            Connections
          </h2>
          {mayConnect && !empty ? connect : null}
        </div>
        {connections.isPending ? <Skeleton /> : null}
        {connections.error ? <ErrorNote error={connections.error} /> : null}
        {empty && admin && info.mode === "demo" ? <SampleConnector info={info} /> : null}
        {empty && !mayConnect && !(admin && info.mode === "demo") ? (
          <EmptyState title="No databases connected yet.">
            An admin of this workspace can connect one.
          </EmptyState>
        ) : null}
        {empty && mayConnect ? <p className="text-sm text-muted-foreground">The databases you connect show up here.</p> : null}
        <ul className="cascade grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {all.map((connection) => (
            <li key={connection.id}>
              <ConnectionCard connection={connection} />
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function Welcome({ readable }: { readable: Connection[] }) {
  const navigate = useNavigate();
  const [chosen, setChosen] = useState<string | null>(null);
  const target = readable.find((connection) => connection.id === chosen) ?? readable[0];
  return (
    <section className="glow flex flex-col gap-6 rounded-2xl border border-border p-6 md:p-10">
      <div className="flex items-center gap-5">
        <Mascot className="size-20 md:size-28" />
        <div>
          <h1 className="text-2xl font-semibold tracking-tight md:text-4xl">{greeting(new Date())}</h1>
          <p className="mt-1 text-muted-foreground md:text-lg">
            {target ? "What are we curious about today?" : "Let's get you some answers."}
          </p>
        </div>
      </div>
      {target ? (
        <QuestionBox
          placeholder={`Ask ${target.name} anything…`}
          onAsk={(question) => {
            void navigate(`/c/${target.id}`, { state: { question } });
          }}
        >
          {readable.length > 1 ? (
            <select
              aria-label="Database to ask"
              value={target.id}
              onChange={(event) => {
                setChosen(event.target.value);
              }}
              className="h-8 max-w-52 rounded-md border border-border bg-muted px-2 text-sm"
            >
              {readable.map((connection) => (
                <option key={connection.id} value={connection.id}>
                  {connection.name}
                </option>
              ))}
            </select>
          ) : null}
        </QuestionBox>
      ) : null}
    </section>
  );
}

export function greeting(now: Date): string {
  const hour = now.getHours();
  if (hour < 5) {
    return "Up late?";
  }
  if (hour < 12) {
    return "Good morning";
  }
  return hour < 18 ? "Good afternoon" : "Good evening";
}

function ConnectionCard({ connection }: { connection: Connection }) {
  const hue = { "--hue": hueFor(connection.name) } as CSSProperties;
  return (
    <SpotlightCard style={hue} className="group flex h-full flex-col gap-4 p-5">
      <div className="flex items-start justify-between">
        <span
          aria-hidden
          className="flex size-11 items-center justify-center rounded-xl bg-[oklch(0.72_0.15_var(--hue)/0.18)] text-[oklch(0.68_0.16_var(--hue))] transition-transform duration-200 group-hover:scale-110 group-hover:-rotate-6"
        >
          <Database className="size-5" />
        </span>
        <ArrowRight
          aria-hidden
          className="size-4 -translate-x-2 text-muted-foreground opacity-0 transition duration-200 group-hover:translate-x-0 group-hover:opacity-100"
        />
      </div>
      <div>
        {/* The link covers the card, so all of it is clickable and there is one link to read. */}
        <Link to={`/c/${connection.id}`} className="text-base font-semibold after:absolute after:inset-0 after:rounded-lg">
          {connection.name}
        </Link>
        <p className="mt-0.5 text-muted-foreground">
          {connection.dialect}
          {connection.server_version ? ` ${connection.server_version}` : ""}
        </p>
      </div>
      <div className="mt-auto flex flex-wrap gap-2">
        {connection.active_version === null ? (
          <Badge>Schema not read yet</Badge>
        ) : (
          <Badge tone="success">Ready to ask</Badge>
        )}
        {connection.status === "insecure" ? (
          <Badge tone="danger">
            <TriangleAlert aria-hidden />
            read credential can write
          </Badge>
        ) : null}
      </div>
    </SpotlightCard>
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
