import { TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

/** A warning that stays on the page. Errors use ErrorNote. */
export function Warning({ children }: { children: ReactNode }) {
  return (
    <p
      role="status"
      className="flex gap-2 rounded-md border border-warning/40 bg-warning/10 p-2 text-sm"
    >
      <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-warning" />
      <span>{children}</span>
    </p>
  );
}
