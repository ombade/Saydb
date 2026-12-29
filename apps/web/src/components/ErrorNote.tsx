import { ApiError } from "@/api/client";

/** An API error as the API worded it, with its hint and trace id when there are some. */
export function ErrorNote({ error }: { error: Error }) {
  const apiError = error instanceof ApiError ? error : null;
  return (
    <div role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm">
      <p className="text-destructive">{error.message}</p>
      {apiError?.hint ? <p className="mt-1 text-muted-foreground">{apiError.hint}</p> : null}
      {apiError?.traceId ? (
        <p className="mt-1 text-xs text-muted-foreground">Trace {apiError.traceId}</p>
      ) : null}
    </div>
  );
}
