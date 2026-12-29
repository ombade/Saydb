import { useMutation } from "@tanstack/react-query";
import { Check, LayoutDashboard, RotateCw, SquarePen, ThumbsDown, ThumbsUp } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "@/api/client";
import { ResultsTable } from "@/ask/ResultsTable";
import { SchemaAnswerView } from "@/ask/SchemaAnswerView";
import type { Turn } from "@/ask/turns";
import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { IconButton } from "@/components/ui/icon-button";
import { Warning } from "@/components/ui/notice";
import { Tooltip } from "@/components/ui/tooltip";
import { useAddVerifiedQuery } from "@/connections/knowledge";
import { useConnection } from "@/connections/queries";
import { AddToDashboard } from "@/dashboards/AddToDashboard";
import { Mascot } from "@/play/Mascot";
import { celebrate } from "@/play/motion";
import { useRunSql } from "@/sql/queries";
import { SqlCode } from "@/sql/SqlCode";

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
  const article = useRef<HTMLElement>(null);
  const { earlier } = turn;
  const again = useRunSql(connectionId);
  const result = turn.result ?? again.data;
  useEffect(() => {
    // A new question goes to the top of the screen, with room below for its answer.
    if (!earlier) {
      article.current?.scrollIntoView({ block: "start", behavior: "smooth" });
    }
  }, [earlier]);
  return (
    <article
      ref={article}
      aria-label={turn.question}
      className="flex min-h-0 scroll-mt-20 animate-enter flex-col gap-4 last:min-h-[55vh]"
    >
      <p className="max-w-[85%] self-end rounded-2xl rounded-br-sm bg-primary px-4 py-2.5 text-primary-foreground">{turn.question}</p>
      <Steps turn={turn} />
      {turn.sql ? (
        <SqlBlock sql={turn.sql} explanation={turn.explanation}>
          {result && result.rows.length > 0 ? (
            <AddAnswer
              connectionId={connectionId}
              title={turn.question}
              sql={turn.sql}
              columns={result.columns}
              rows={result.rows}
            />
          ) : null}
        </SqlBlock>
      ) : null}
      {turn.earlier && turn.status === "answered" && turn.sql ? (
        <RunAgain run={again} sql={turn.sql} />
      ) : null}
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
      {turn.schemaAnswer ? (
        <SchemaAnswerView answer={turn.schemaAnswer} connectionId={connectionId} onAsk={onAnswer} />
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
      {turn.proposedEarlier ? (
        <p className="text-sm">
          This proposed a change.{" "}
          <Link to="/approvals" className="underline">
            Open approvals
          </Link>
        </p>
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
    <div className="flex items-center gap-3">
      {asking ? <Mascot mood="thinking" className="size-12" /> : null}
      <ol aria-label="Steps" className="flex flex-col gap-1 text-xs text-muted-foreground">
        {turn.standalone && turn.standalone !== turn.question ? (
          <Step>Understood as: {turn.standalone}</Step>
        ) : null}
        {turn.tables.length > 0 && !turn.schemaAnswer ? <Step>Tables: {turn.tables.join(", ")}</Step> : null}
        {asking ? (
          <li aria-live="polite" className="text-sm text-foreground">
            {progressText(turn)}
          </li>
        ) : null}
      </ol>
    </div>
  );
}

function Step({ children }: { children: ReactNode }) {
  return (
    <li className="flex animate-enter gap-1.5">
      <Check aria-hidden className="mt-0.5 size-3 shrink-0 text-success" />
      <span>{children}</span>
    </li>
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

/** `children` are more actions for the row of buttons. */
function SqlBlock({
  sql,
  explanation,
  children,
}: {
  sql: string;
  explanation: string;
  children?: ReactNode;
}) {
  return (
    <details open className="overflow-hidden rounded-lg border border-border bg-card text-sm">
      <summary className="px-4 py-3">{explanation || "SQL"}</summary>
      <div className="relative border-t border-border bg-muted/50">
        <SqlCode sql={sql} className="p-4 pr-32" />
        <div className="absolute top-2 right-2 flex">
          {children}
          <Tooltip text="Open in the SQL editor">
            <Button asChild variant="ghost" size="icon">
              <Link to="sql" state={{ sql }} aria-label="Open in the SQL editor">
                <SquarePen />
              </Link>
            </Button>
          </Tooltip>
          <CopyButton text={sql} label="Copy the SQL" />
        </div>
      </div>
    </details>
  );
}

function AddAnswer(answer: {
  connectionId: string;
  title: string;
  sql: string;
  columns: string[];
  rows: unknown[][];
}) {
  const [open, setOpen] = useState(false);
  const connection = useConnection(answer.connectionId);
  if (connection.data?.dialect === "mongodb") {
    return null; // dashboards need SQL
  }
  return (
    <>
      <IconButton
        label="Add to dashboard"
        onClick={() => {
          setOpen(true);
        }}
      >
        <LayoutDashboard />
      </IconButton>
      <AddToDashboard {...answer} open={open} onOpenChange={setOpen} />
    </>
  );
}

/** An earlier answer keeps its SQL but not its rows; this gets them as they are now. */
function RunAgain({ run, sql }: { run: ReturnType<typeof useRunSql>; sql: string }) {
  if (run.data) {
    return <ResultsTable columns={run.data.columns} rows={run.data.rows} truncated={run.data.truncated} />;
  }
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
      <Button
        size="sm"
        variant="secondary"
        loading={run.isPending}
        onClick={() => {
          run.mutate({ sql });
        }}
      >
        <RotateCw aria-hidden />
        Run again
      </Button>
      <span>Rows aren't stored. Run it again to see them as they are now.</span>
      {run.isError ? <ErrorNote error={run.error} /> : null}
    </div>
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
            onClick={(event) => {
              const button = event.currentTarget;
              feedback.mutate(true, {
                onSuccess: () => {
                  celebrate(button);
                },
              });
            }}
          >
            <ThumbsUp aria-hidden />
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
            <ThumbsDown aria-hidden />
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
