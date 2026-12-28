import { Link, useLocation } from "react-router";

import { cn } from "@/lib/utils";
import { SECTIONS } from "@/shell/sections";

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
  return (
    <nav aria-label="Main" className="flex flex-col gap-1 p-2">
      {SECTIONS.map((section) => {
        const current = section.matches(pathname);
        return (
          <Link
            key={section.to}
            to={section.to}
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
          </Link>
        );
      })}
    </nav>
  );
}
