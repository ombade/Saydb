import { RotateCw } from "lucide-react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";

/** An error of a step, with the button that does the same again. */
export function PlanningError({ error, onRetry }: { error: Error; onRetry: () => void }) {
  return (
    <div className="flex flex-col gap-2">
      <ErrorNote error={error} />
      <Button size="sm" variant="secondary" className="self-start" onClick={onRetry}>
        <RotateCw aria-hidden />
        Try again
      </Button>
    </div>
  );
}
