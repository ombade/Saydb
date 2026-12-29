import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  type ConnectionDetail,
  type IngestOut,
  isActive,
  type Job,
  useCancelJob,
  useIngest,
  useJob,
} from "@/connections/queries";

/** Reading the schema: the estimate first, then the job with its progress (LLD 7, P3-08). */
export function IngestionPanel({ connection }: { connection: ConnectionDetail }) {
  const [jobId, setJobId] = useState<string | null>(connection.latest_job?.id ?? null);
  const queryClient = useQueryClient();
  const job = useJob(jobId, () => {
    void queryClient.invalidateQueries({ queryKey: ["connections", connection.id] });
    void queryClient.invalidateQueries({ queryKey: ["schema", connection.id] });
  });
  const running = isActive(job.data);
  return (
    <section aria-labelledby="ingestion" className="rounded-md border border-border bg-card p-4">
      <h2 id="ingestion" className="font-medium">
        Schema
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {connection.active_version
          ? "Read. Refresh after the database changes; only changed tables are read again."
          : "Not read yet. Questions need the schema first."}
      </p>
      {job.data ? <JobProgress job={job.data} /> : null}
      {running ? null : (
        <StartIngestion
          connectionId={connection.id}
          refresh={connection.active_version !== null}
          onStarted={setJobId}
        />
      )}
    </section>
  );
}

function JobProgress({ job }: { job: Job }) {
  const cancel = useCancelJob();
  const percent = Math.round(job.progress * 100);
  return (
    <div className="mt-4 flex flex-col gap-2 text-sm">
      <div className="flex items-center justify-between">
        <span>{job.message || job.state}</span>
        <span className="text-muted-foreground">
          {job.done} of {job.total}
          {job.failed > 0 ? `, ${job.failed} failed` : ""}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label="Reading the schema"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full bg-primary transition-all" style={{ width: `${percent}%` }} />
      </div>
      {job.state === "failed" ? <p className="text-destructive">{job.error}</p> : null}
      {job.state === "cancelled" ? <p className="text-muted-foreground">Cancelled.</p> : null}
      {isActive(job) ? (
        <Button
          variant="secondary"
          size="sm"
          className="self-start"
          disabled={cancel.isPending}
          onClick={() => {
            cancel.mutate(job.id);
          }}
        >
          Cancel
        </Button>
      ) : null}
    </div>
  );
}

function StartIngestion({
  connectionId,
  refresh,
  onStarted,
}: {
  connectionId: string;
  refresh: boolean;
  onStarted: (jobId: string) => void;
}) {
  const [schemas, setSchemas] = useState("");
  const [describe, setDescribe] = useState(true);
  const [estimate, setEstimate] = useState<IngestOut | null>(null);
  const ingest = useIngest(connectionId);
  const request = (confirm: boolean) => ({
    schemas: schemaList(schemas),
    describe,
    confirm,
  });
  return (
    <div className="mt-4 flex flex-col gap-3 text-sm">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1.5">
          <label htmlFor="schemas" className="font-medium">
            Schemas
          </label>
          <Input
            id="schemas"
            className="w-64"
            placeholder="all of them"
            value={schemas}
            onChange={(event) => {
              setSchemas(event.target.value);
              setEstimate(null);
            }}
          />
        </div>
        <label className="flex h-9 items-center gap-2">
          <input
            type="checkbox"
            checked={describe}
            onChange={(event) => {
              setDescribe(event.target.checked);
              setEstimate(null);
            }}
          />
          Describe tables with the model
        </label>
        <Button
          variant="secondary"
          disabled={ingest.isPending}
          onClick={() => {
            ingest.mutate(request(false), { onSuccess: setEstimate });
          }}
        >
          {refresh ? "Refresh" : "Read schema"}
        </Button>
      </div>
      {estimate ? (
        <Estimate
          estimate={estimate}
          starting={ingest.isPending}
          onStart={() => {
            ingest.mutate(request(true), {
              onSuccess: (started) => {
                setEstimate(null);
                if (started.job) {
                  onStarted(started.job.id);
                }
              },
            });
          }}
        />
      ) : null}
      {ingest.error ? <ErrorNote error={ingest.error} /> : null}
    </div>
  );
}

function Estimate({
  estimate,
  starting,
  onStart,
}: {
  estimate: IngestOut;
  starting: boolean;
  onStart: () => void;
}) {
  const numbers = estimate.estimate;
  return (
    <div className="rounded-md bg-muted p-3">
      <p>
        {numbers.tables} tables, {numbers.unchanged} unchanged.{" "}
        {estimate.describes
          ? `Describing ${numbers.to_describe} takes about ${numbers.llm_calls} model calls (${numbers.tokens.toLocaleString()} tokens), at most ${numbers.llm_calls_allowed}.`
          : "No model calls: tables won't get descriptions."}
      </p>
      <Button size="sm" className="mt-2" disabled={starting} onClick={onStart}>
        Start
      </Button>
    </div>
  );
}

/** "public, sales" -> ["public", "sales"]; empty means every schema. */
export function schemaList(text: string): string[] | null {
  const names = text
    .split(",")
    .map((name) => name.trim())
    .filter((name) => name !== "");
  return names.length > 0 ? names : null;
}
