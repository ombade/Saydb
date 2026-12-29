import { Check, CircleAlert, LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { type Draft, isDirty } from "@/dashboards/page/draft";

/** Whether the last change is kept. */
export function SaveStatus({ draft, onRetry }: { draft: Draft; onRetry: () => void }) {
  if (draft.failure) {
    return (
      <span role="status" className="flex items-center gap-1 text-destructive">
        <CircleAlert aria-hidden className="size-3.5" />
        Not saved
        {draft.conflict ? null : (
          <>
            <span className="max-w-60 truncate text-muted-foreground" title={draft.failure.error.message}>
              {draft.failure.error.message}
            </span>
            <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={onRetry}>
              Save again
            </Button>
          </>
        )}
      </span>
    );
  }
  const busy = draft.saving || isDirty(draft);
  return (
    <span role="status" className="flex items-center gap-1">
      {busy ? (
        <LoaderCircle aria-hidden className="size-3.5 animate-spin" />
      ) : (
        <Check aria-hidden className="size-3.5" />
      )}
      {busy ? "Saving…" : "Saved"}
    </span>
  );
}
