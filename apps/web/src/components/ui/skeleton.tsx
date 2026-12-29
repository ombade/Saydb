import { cn } from "@/lib/utils";

/** Grey shapes where content will appear. `lines` is roughly how many rows to expect. */
export function Skeleton({ lines = 3, className }: { lines?: number; className?: string }) {
  return (
    <div role="status" className={cn("flex flex-col gap-3", className)}>
      <span className="sr-only">Loading</span>
      {Array.from({ length: lines }, (_, line) => (
        <div
          key={line}
          className="h-9 animate-pulse rounded-md bg-muted"
          style={{ width: `${100 - (line % 3) * 12}%` }}
        />
      ))}
    </div>
  );
}
