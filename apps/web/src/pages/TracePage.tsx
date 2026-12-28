import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router";

import { api, unwrap } from "@/api/client";
import { ErrorNote } from "@/components/ErrorNote";
import { Skeleton } from "@/components/ui/skeleton";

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
  return (
    <section>
      <h1 className="text-xl font-semibold">Trace</h1>
      <dl className="mt-4 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Question</dt>
        <dd>{data.question}</dd>
        {data.standalone_question && data.standalone_question !== data.question ? (
          <>
            <dt className="text-muted-foreground">Understood as</dt>
            <dd>{data.standalone_question}</dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Outcome</dt>
        <dd>{data.outcome}</dd>
        <dt className="text-muted-foreground">Feedback</dt>
        <dd>{data.feedback === null ? "none" : data.feedback ? "right" : "wrong"}</dd>
        <dt className="text-muted-foreground">Id</dt>
        <dd className="font-mono text-xs">{data.id}</dd>
      </dl>
      <table className="mt-6 w-full text-left text-sm">
        <thead className="text-muted-foreground">
          <tr>
            <th scope="col" className="py-1 font-medium">Stage</th>
            <th scope="col" className="py-1 font-medium">Time</th>
            <th scope="col" className="py-1 font-medium">Model calls</th>
            <th scope="col" className="py-1 font-medium">Tokens in / out</th>
            <th scope="col" className="py-1 font-medium">Error</th>
          </tr>
        </thead>
        <tbody>
          {data.spans.map((span, index) => (
            <tr key={`${span.name}-${index.toString()}`} className="border-t border-border">
              <td className="py-1">{span.name}</td>
              <td className="py-1">{Math.round(span.duration_ms).toLocaleString()} ms</td>
              <td className="py-1">{span.llm_calls}</td>
              <td className="py-1">
                {span.input_tokens.toLocaleString()} / {span.output_tokens.toLocaleString()}
              </td>
              <td className="py-1 text-destructive">{span.error ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
