import type { ReactNode } from "react";

import { Mascot, type Mood } from "@/play/Mascot";

/** What a list shows when it has nothing: what goes there, and the next thing to do. */
export function EmptyState({
  mood = "idle",
  title,
  children,
  action,
}: {
  mood?: Mood;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex animate-enter flex-col items-center gap-2 rounded-lg border border-dashed border-border px-6 py-12 text-center text-sm">
      <Mascot mood={mood} className="mb-2 size-20" />
      <p className="font-medium">{title}</p>
      {children ? <div className="max-w-md text-muted-foreground">{children}</div> : null}
      {action ? <div className="mt-3">{action}</div> : null}
    </div>
  );
}
