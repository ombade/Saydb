import type { ReactNode } from "react";

/** What a list shows when it has nothing: what goes there, and the next thing to do. */
export function EmptyState({
  icon,
  title,
  children,
  action,
}: {
  icon: ReactNode;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex animate-enter flex-col items-center gap-2 rounded-lg border border-dashed border-border px-6 py-12 text-center text-sm">
      <span aria-hidden className="mb-1 rounded-lg border border-border bg-card p-2.5 text-muted-foreground [&_svg]:size-5">
        {icon}
      </span>
      <p className="font-medium">{title}</p>
      {children ? <div className="max-w-md text-muted-foreground">{children}</div> : null}
      {action ? <div className="mt-3">{action}</div> : null}
    </div>
  );
}
