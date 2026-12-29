import { Link, useLocation } from "react-router";

import { cn } from "@/lib/utils";
import { useSections } from "@/shell/sections";
import { useWrites } from "@/writes/queries";

/** The main navigation. The labels are always in the page, so the links have names while the
 * sidebar is narrow; `labelClassName` only fades them. */
export function SectionLinks({
  labelClassName,
  onNavigate,
}: {
  labelClassName?: string;
  onNavigate?: () => void;
}) {
  const { pathname } = useLocation();
  const sections = useSections();
  const waiting = useWrites("previewed").data?.length ?? 0;
  return (
    <nav aria-label="Main" className="flex flex-col gap-1 p-2">
      {sections.map((section) => {
        const current = section.matches(pathname);
        const count = section.to === "/approvals" ? waiting : 0;
        return (
          <Link
            key={section.to}
            to={section.to}
            aria-label={count > 0 ? `${section.label}, ${count} waiting` : undefined}
            aria-current={current ? "page" : undefined}
            onClick={onNavigate}
            className={cn(
              "relative flex h-10 items-center gap-3 overflow-hidden rounded-md px-3 text-sm whitespace-nowrap transition-colors duration-150",
              current
                ? "bg-primary/10 font-medium text-primary"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <section.icon aria-hidden className="size-4 shrink-0" />
            <span className={labelClassName}>{section.label}</span>
            {count > 0 ? (
              // On the icon, so it also shows while the sidebar is narrow.
              <span className="absolute top-0.5 left-6 min-w-4 rounded-full bg-warning px-1 text-center text-[0.65rem] leading-4 font-semibold text-background">
                {count}
              </span>
            ) : null}
          </Link>
        );
      })}
    </nav>
  );
}
