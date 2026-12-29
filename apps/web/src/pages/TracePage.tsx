import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { useState } from "react";
import { useParams } from "react-router";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { ErrorNote } from "@/components/ErrorNote";
import { Badge, type BadgeTone } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { CopyButton } from "@/components/ui/copy-button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { SqlCode } from "@/sql/SqlCode";

type Span = components["schemas"]["Span"];

const STAGES: Record<string, string> = {
  rewrite: "Understand the question",
  retrieve: "Find the tables",
  structure: "Check if it is about the tables themselves",
  completeness: "Check that nothing is missing",
  generate: "Write the query",
  execute: "Run the query",
  refresh: "Read the schema again",
  result_checks: "Check the result",
  propose: "Preview the change",
  dashboard_form: "Decide what to ask",
  dashboard_plan: "Plan the charts",
  dashboard_edit: "Plan the edits",
};
const OUTCOMES: Record<string, { text: string; tone: BadgeTone }> = {
  answer: { text: "Answered", tone: "success" },
  schema_answer: { text: "Answered from the schema", tone: "success" },
  clarification: { text: "Asked back", tone: "warning" },
  refusal: { text: "Not in the database", tone: "neutral" },
  write_proposal: { text: "Proposed a change", tone: "accent" },
  dashboard_form: { text: "Asked before planning", tone: "neutral" },
  dashboard_plan: { text: "Planned a dashboard", tone: "success" },
  dashboard_edit: { text: "Edited a dashboard", tone: "success" },
};

/** What happened while a question was answered: each stage with its time, model and tokens.
 * Traces never hold result rows. */
export function TracePage() {
  const { traceId = "" } = useParams();
  const trace = useQuery({
    queryKey: ["traces", traceId],
    queryFn: async () =>
      unwrap(await api.GET("/v1/traces/{trace_id}", { params: { path: { trace_id: traceId } } })),
  });
  if (trace.isPending) {
    return <Skeleton />;
  }
  if (trace.isError) {
    return <ErrorNote error={trace.error} />;
  }
  const data = trace.data;
  const outcome = OUTCOMES[data.outcome] ?? { text: data.outcome.replaceAll("_", " "), tone: "danger" };
  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-xl font-semibold">Trace</h1>
        <p className="text-lg">{data.question}</p>
        {data.standalone_question && data.standalone_question !== data.question ? (
          <p className="text-sm text-muted-foreground">Understood as: {data.standalone_question}</p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <Badge tone={outcome.tone}>{outcome.text}</Badge>
          {data.feedback === null || data.feedback === undefined ? null : (
            <Badge tone={data.feedback ? "success" : "danger"}>Marked {data.feedback ? "right" : "wrong"}</Badge>
          )}
          <span>{new Date(data.created_at).toLocaleString()}</span>
          <span className="flex items-center font-mono">
            {data.id}
            <CopyButton text={data.id} label="Copy the id" />
          </span>
        </div>
      </div>
      <Timeline spans={data.spans} />
    </section>
  );
}

function Timeline({ spans }: { spans: Span[] }) {
  const start = Math.min(...spans.map((span) => Date.parse(span.started_at)));
  const end = Math.max(...spans.map((span) => Date.parse(span.started_at) + span.duration_ms));
  const total = Math.max(1, end - start);
  const slowest = Math.max(...spans.map((span) => span.duration_ms));
  const sum = (pick: (span: Span) => number) => spans.reduce((all, span) => all + pick(span), 0);
  if (spans.length === 0) {
    return <p className="text-sm text-muted-foreground">No stage was recorded.</p>;
  }
  return (
    <>
      <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <Figure label="Time" value={seconds(total)} />
        <Figure label="Model calls" value={sum((span) => span.llm_calls).toLocaleString()} />
        <Figure label="Tokens in" value={sum((span) => span.input_tokens).toLocaleString()} />
        <Figure label="Tokens out" value={sum((span) => span.output_tokens).toLocaleString()} />
      </dl>
      <ol aria-label="Stages" className="flex flex-col rounded-lg border border-border bg-card">
        {spans.map((span, index) => (
          <Stage
            key={`${span.name}-${index}`}
            span={span}
            from={(Date.parse(span.started_at) - start) / total}
            share={span.duration_ms / total}
            slowest={spans.length > 1 && span.duration_ms === slowest}
          />
        ))}
      </ol>
    </>
  );
}

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <Card>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-2xl font-semibold tabular-nums">{value}</dd>
    </Card>
  );
}

/** One stage: its bar starts where it began, so gaps and the slow one stand out. */
function Stage({ span, from, share, slowest }: { span: Span; from: number; share: number; slowest: boolean }) {
  const [open, setOpen] = useState(false);
  const name = STAGES[span.name] ?? span.name.replaceAll("_", " ");
  const failed = span.error !== null && span.error !== undefined;
  return (
    <li className="border-t border-border first:border-t-0">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
        className="grid w-full grid-cols-[1rem_1fr_auto] items-center gap-x-3 gap-y-2 px-4 py-3 text-left text-sm transition-colors duration-150 outline-none hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset md:grid-cols-[1rem_16rem_1fr_5rem]"
      >
        <ChevronRight aria-hidden className={cn("size-4 text-muted-foreground transition-transform duration-150", open && "rotate-90")} />
        <span className="flex flex-wrap items-center gap-2">
          {name}
          {failed ? <Badge tone="danger">{span.error}</Badge> : null}
          {slowest ? <Badge tone="warning">slowest</Badge> : null}
        </span>
        <span aria-hidden className="relative col-span-3 h-2.5 rounded-full bg-muted md:col-span-1">
          <span
            className={cn("absolute inset-y-0 min-w-1 rounded-full", failed ? "bg-destructive" : slowest ? "bg-warning" : "bg-primary")}
            style={{ left: `${Math.min(99, from * 100)}%`, width: `${share * 100}%` }}
          />
        </span>
        <span className="col-start-3 row-start-1 text-right text-muted-foreground tabular-nums md:col-start-4">
          {seconds(span.duration_ms)}
        </span>
      </button>
      {open ? <Details span={span} /> : null}
    </li>
  );
}

function Details({ span }: { span: Span }) {
  const { sql, ...outputs } = span.outputs ?? {};
  const facts: [string, unknown][] = [
    ...(span.llm_calls > 0
      ? ([
          ["model", span.models],
          ["prompts", span.prompts],
          ["model calls", span.llm_calls],
          ["tokens in / out", `${span.input_tokens.toLocaleString()} / ${span.output_tokens.toLocaleString()}`],
        ] satisfies [string, unknown][])
      : []),
    ...(span.tool_calls > 0 ? ([["tool calls", span.tool_calls]] satisfies [string, unknown][]) : []),
    ...Object.entries({ ...span.inputs, ...outputs }),
  ];
  return (
    <div className="flex animate-enter flex-col gap-3 px-11 pb-4">
      {typeof sql === "string" ? (
        <SqlCode sql={sql} className="rounded-md border border-border bg-muted/50 p-3" />
      ) : null}
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-xs">
        {facts.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-muted-foreground">{name.replaceAll("_", " ")}</dt>
            <dd className="min-w-0 break-words">{shown(value)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function shown(value: unknown): string {
  if (Array.isArray(value)) {
    return value.map(shown).join(", ") || "none";
  }
  if (typeof value === "boolean") {
    return value ? "yes" : "no";
  }
  return typeof value === "string" ? value : typeof value === "number" ? value.toLocaleString() : JSON.stringify(value);
}

function seconds(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}
