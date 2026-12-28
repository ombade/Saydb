import { useMutation } from "@tanstack/react-query";
import { Link } from "react-router";

import { api, unwrap } from "@/api/client";
import { ResultsTable } from "@/ask/ResultsTable";
import type { Turn } from "@/ask/turns";
import { useIsAdmin } from "@/auth/session";
import { Button } from "@/components/ui/button";
import { Warning } from "@/components/ui/notice";
import { useAddVerifiedQuery } from "@/connections/knowledge";

/** One question with its steps and outcome. `onAnswer` asks a clarification's option. */
export function TurnView({
  turn,
  connectionId,
  onAnswer,
}: {
  turn: Turn;
  connectionId: string;
  onAnswer: (text: string) => void;
}) {
  return (
    <article aria-label={turn.question} className="flex flex-col gap-3">
      <p className="self-end rounded-md bg-muted px-3 py-2 text-sm">{turn.question}</p>
      <Steps turn={turn} />
      {turn.sql ? <SqlBlock sql={turn.sql} explanation={turn.explanation} /> : null}
      {turn.result ? <ResultsTable {...turn.result} /> : null}
      {turn.warnings.map((warning) => (
        <Warning key={warning.check}>
          {warning.message}
        </Warning>
      ))}
      {turn.assumptions.length > 0 ? (
        <div className="text-sm text-muted-foreground">
          <p className="font-medium">Assumed:</p>
          <ul className="list-disc pl-5">
            {turn.assumptions.map((assumption) => (
              <li key={assumption}>{assumption}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {turn.glossaryTerms.length > 0 ? (
        <p className="text-sm text-muted-foreground">
          Glossary terms used: {turn.glossaryTerms.join(", ")}
        </p>
      ) : null}
      {turn.clarification ? (
        <div className="text-sm">
          <p>{turn.clarification.clarifying_question}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {turn.clarification.options.map((option) => (
              <Button
                key={option}
                variant="secondary"
                size="sm"
                onClick={() => {
                  onAnswer(option);
                }}
              >
                {option}
              </Button>
            ))}
          </div>
        </div>
      ) : null}
      {turn.refusal ? (
        <p className="text-sm">The database doesn't hold this: {turn.refusal}</p>
      ) : null}
      {turn.proposal ? (
        <div className="rounded-md border border-border bg-card p-3 text-sm">
          <p>
            This would change {turn.proposal.affected_rows.toLocaleString()} rows. Nothing has
            been written; it waits for approval.
          </p>
          <Link to="/approvals" className="mt-1 inline-block underline">
            Open approvals
          </Link>
        </div>
      ) : null}
      {turn.error ? (
        <div role="alert" className="rounded-md border border-destructive/40 p-3 text-sm">
          <p className="text-destructive">{turn.error.message}</p>
          {turn.error.hint ? <p className="text-muted-foreground">{turn.error.hint}</p> : null}
        </div>
      ) : null}
      {turn.status === "stopped" ? <p className="text-sm text-muted-foreground">Stopped.</p> : null}
      {turn.traceId && turn.status !== "asking" ? (
        <Footer
          connectionId={connectionId}
          traceId={turn.traceId}
          answered={turn.status === "answered"}
        />
      ) : null}
    </article>
  );
}

function Steps({ turn }: { turn: Turn }) {
  const asking = turn.status === "asking";
  return (
    <ol aria-label="Steps" className="flex flex-col gap-1 text-xs text-muted-foreground">
      {turn.standalone && turn.standalone !== turn.question ? (
        <li>Understood as: {turn.standalone}</li>
      ) : null}
      {turn.tables.length > 0 ? <li>Tables: {turn.tables.join(", ")}</li> : null}
      {asking ? <li aria-live="polite">{progressText(turn)}</li> : null}
    </ol>
  );
}

function progressText(turn: Turn): string {
  if (turn.sql) {
    return "Running the query…";
  }
  if (turn.tables.length > 0) {
    return "Writing SQL…";
  }
  return "Finding the tables…";
}

function SqlBlock({ sql, explanation }: { sql: string; explanation: string }) {
  return (
    <details open className="rounded-md border border-border bg-card text-sm">
      <summary className="cursor-pointer px-3 py-2">{explanation || "SQL"}</summary>
      <pre className="overflow-x-auto border-t border-border bg-muted p-3 text-xs">{sql}</pre>
    </details>
  );
}

function Footer({
  connectionId,
  traceId,
  answered,
}: {
  connectionId: string;
  traceId: string;
  answered: boolean;
}) {
  const admin = useIsAdmin();
  const save = useAddVerifiedQuery(connectionId);
  const feedback = useMutation({
    mutationFn: async (correct: boolean) =>
      unwrap(await api.POST("/v1/feedback", { body: { trace_id: traceId, correct } })),
  });
  const given = feedback.data?.correct;
  return (
    <div className="flex items-center gap-2 text-xs text-muted-foreground">
      {answered ? (
        <>
          <span>Right answer?</span>
          <Button
            variant={given === true ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={given === true}
            disabled={feedback.isPending}
            onClick={() => {
              feedback.mutate(true);
            }}
          >
            Yes
          </Button>
          <Button
            variant={given === false ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={given === false}
            disabled={feedback.isPending}
            onClick={() => {
              feedback.mutate(false);
            }}
          >
            No
          </Button>
        </>
      ) : null}
      {admin && given === true ? (
        <Button
          variant="ghost"
          size="sm"
          disabled={save.isPending || save.isSuccess}
          onClick={() => {
            save.mutate({ trace_id: traceId });
          }}
        >
          {save.isSuccess ? "Saved as a verified query" : "Save as verified query"}
        </Button>
      ) : null}
      {feedback.isError ? <span className="text-destructive">{feedback.error.message}</span> : null}
      {save.isError ? <span className="text-destructive">{save.error.message}</span> : null}
      <Link to={`/traces/${traceId}`} className="ml-auto underline">
        Show trace
      </Link>
    </div>
  );
}
