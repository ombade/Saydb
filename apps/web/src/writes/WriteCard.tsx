import { useEffect, useRef, useState } from "react";

import { ResultsTable } from "@/ask/ResultsTable";
import { useMe } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { useApprove, useExecute, useReject, type WriteRequest } from "@/writes/queries";

const STATE_TEXT: Record<string, string> = {
  previewed: "Waiting for approval",
  approved: "Approved, not run yet",
  rejected: "Rejected",
  expired: "Expired",
  executing: "Running, or its outcome is unknown",
  executed: "Done",
  rolled_back: "Rolled back: the rows changed since the preview",
};

/** One proposed change: what it would do, and the buttons the caller may use (LLD 11). */
export function WriteCard({ write }: { write: WriteRequest }) {
  const label = `Change ${write.id.slice(0, 8)}`;
  return (
    <article aria-label={label} className="flex flex-col gap-3 rounded-md border border-border p-4 text-sm">
      <div className="flex items-baseline gap-3">
        <h2 className="font-medium">{label}</h2>
        <span className="text-muted-foreground">{STATE_TEXT[write.state] ?? write.state}</span>
        {write.state === "previewed" ? <Countdown until={write.expires_at} /> : null}
      </div>
      <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs">{write.sql}</pre>
      <Preview write={write} />
      <Actions write={write} />
      {write.outcome ? <Outcome outcome={write.outcome} /> : null}
    </article>
  );
}

function Preview({ write }: { write: WriteRequest }) {
  const { preview } = write;
  const columns = preview.sample_rows[0] ? Object.keys(preview.sample_rows[0]) : [];
  return (
    <div className="flex flex-col gap-2">
      <p>
        Changes <strong>{preview.affected_rows.toLocaleString()}</strong>{" "}
        {preview.affected_rows === 1 ? "row" : "rows"}.
        {write.write_policy === "second_person"
          ? " Someone other than the requester must approve it."
          : " The requester or an admin approves it."}
      </p>
      {preview.cascades.length > 0 ? (
        <p role="status" className="rounded-md border border-amber-300 p-2">
          Also deletes through foreign keys: {preview.cascades.join(", ")}
        </p>
      ) : null}
      {preview.triggers.length > 0 ? (
        <p role="status" className="rounded-md border border-amber-300 p-2">
          Triggers that will run: {preview.triggers.join(", ")}
        </p>
      ) : null}
      {columns.length > 0 ? (
        <div>
          <p className="mb-1 text-xs text-muted-foreground">Some of the rows it changes, as they are now:</p>
          <ResultsTable
            columns={columns}
            rows={preview.sample_rows.map((row) => columns.map((column) => row[column]))}
            truncated={preview.sample_rows.length < preview.affected_rows}
          />
        </div>
      ) : null}
    </div>
  );
}

function Actions({ write }: { write: WriteRequest }) {
  const me = useMe().data;
  const approve = useApprove();
  const reject = useReject();
  const execute = useExecute();
  // One key per card: a retry after a lost answer reuses it, and the API returns the first result.
  const key = useRef(crypto.randomUUID());
  if (!me) {
    return null;
  }
  const mine = write.requested_by === me.user_id;
  const admin = me.role === "admin";
  const mayApprove = write.write_policy === "second_person" ? !mine : mine || admin;
  const mayRun = me.user_id === write.requested_by || me.user_id === write.approved_by;
  const busy = approve.isPending || reject.isPending || execute.isPending;
  const error = approve.error ?? reject.error ?? execute.error;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        {write.state === "previewed" && mayApprove ? (
          <Button
            size="sm"
            disabled={busy}
            onClick={() => {
              approve.mutate({ id: write.id, sqlHash: write.sql_hash });
            }}
          >
            Approve
          </Button>
        ) : null}
        {write.state === "previewed" && (mine || admin) ? (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => {
              reject.mutate(write.id);
            }}
          >
            Reject
          </Button>
        ) : null}
        {write.state === "approved" && mayRun ? (
          <Button
            size="sm"
            disabled={busy}
            onClick={() => {
              execute.mutate({ id: write.id, key: key.current });
            }}
          >
            Run the change
          </Button>
        ) : null}
        {write.state === "previewed" && mine && write.write_policy === "second_person" ? (
          <span className="text-xs text-muted-foreground">You asked for this; someone else approves it.</span>
        ) : null}
      </div>
      {error ? <ErrorNote error={error} /> : null}
    </div>
  );
}

/** `affected_rows` once it committed; `error` (scrubbed by the API) when it didn't. */
function Outcome({ outcome }: { outcome: Record<string, unknown> }) {
  const rows = outcome.affected_rows;
  return (
    <p className="text-muted-foreground">
      {typeof rows === "number" ? `Changed ${rows.toLocaleString()} rows.` : null}
      {typeof outcome.error === "string" ? ` ${outcome.error}` : null}
    </p>
  );
}

function Countdown({ until }: { until: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => {
      setNow(Date.now());
    }, 1_000);
    return () => {
      window.clearInterval(timer);
    };
  }, []);
  const left = Math.max(0, new Date(until).getTime() - now);
  const minutes = Math.floor(left / 60_000);
  const seconds = Math.floor((left % 60_000) / 1_000);
  return (
    <span className="ml-auto text-xs text-muted-foreground">
      {left === 0
        ? "approval window closed"
        : `expires in ${minutes.toString()}:${seconds.toString().padStart(2, "0")}`}
    </span>
  );
}
