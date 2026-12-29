import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** A panel. `interactive` is for one that is a link or holds one covering it. */
export function Card({
  className,
  interactive = false,
  ...props
}: ComponentProps<"div"> & { interactive?: boolean }) {
  return (
    <div
      className={cn(
        "rounded-lg border border-border bg-card p-4 text-sm",
        interactive &&
          "transition-colors duration-150 focus-within:border-border-strong hover:border-border-strong hover:bg-muted/60",
        className,
      )}
      {...props}
    />
  );
}
