import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { EmptyState } from "@/components/ui/empty-state";
import { cn } from "@/lib/utils";
import { useWrites, type WriteState } from "@/writes/queries";
import { WriteCard } from "@/writes/WriteCard";

const FILTERS: { state: WriteState | null; label: string }[] = [
  { state: "previewed", label: "Waiting" },
  { state: "approved", label: "Approved" },
  { state: null, label: "All" },
];

/** Changes that questions proposed. Nothing is written until someone approves and runs it. */
export function ApprovalsPage() {
  const [state, setState] = useState<WriteState | null>("previewed");
  const writes = useWrites(state);
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">Approvals</h1>
      <div role="group" aria-label="Show" className="flex gap-1">
        {FILTERS.map((filter) => (
          <button
            key={filter.label}
            type="button"
            aria-pressed={state === filter.state}
            onClick={() => {
              setState(filter.state);
            }}
            className={cn(
              "rounded-md px-3 py-1.5 text-sm transition-colors duration-150 outline-none focus-visible:ring-2 focus-visible:ring-ring",
              state === filter.state
                ? "bg-muted font-medium"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            {filter.label}
          </button>
        ))}
      </div>
      {writes.isError ? <ErrorNote error={writes.error} /> : null}
      {writes.data?.length === 0 ? (
        <EmptyState title="Nothing here.">Changes that questions propose wait here until someone approves them.</EmptyState>
      ) : null}
      {writes.data?.map((write) => (
        <WriteCard key={write.id} write={write} />
      ))}
    </div>
  );
}
