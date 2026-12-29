import { Lock, RotateCw } from "lucide-react";

import { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { isTableRefused } from "@/dashboards/page/labels";

/** Why one chart has no data. The other cards don't notice. */
export function ChartProblem({
  title,
  error,
  retrying,
  onRetry,
}: {
  title: string;
  error: Error;
  retrying: boolean;
  onRetry: () => void;
}) {
  if (isTableRefused(error)) {
    return (
      <div className="flex h-full flex-col justify-center gap-1 overflow-y-auto text-muted-foreground">
        <p className="flex items-center gap-2 font-medium text-foreground">
          <Lock aria-hidden className="size-4 shrink-0" />
          You don't have access to this data
        </p>
        <p>This chart reads a table you may not open. An admin can give you access.</p>
      </div>
    );
  }
  const hint = error instanceof ApiError ? error.hint : null;
  return (
    <div role="alert" className="flex h-full flex-col items-start gap-1 overflow-y-auto">
      <p className="wrap-anywhere text-destructive">{error.message}</p>
      {hint ? <p className="text-muted-foreground">{hint}</p> : null}
      <Button
        size="sm"
        variant="secondary"
        className="mt-1 h-7 px-2 print:hidden"
        loading={retrying}
        aria-label={`Try again: ${title}`}
        onClick={onRetry}
      >
        {retrying ? null : <RotateCw aria-hidden />}
        Try again
      </Button>
    </div>
  );
}
