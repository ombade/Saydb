import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useState } from "react";

import { cn } from "@/lib/utils";
import { Mascot } from "@/play/Mascot";
import { SectionLinks } from "@/shell/SectionLinks";

/** Icons only until the mouse or keyboard focus is in it, then it opens over the page, so
 * nothing moves. Following a link folds it, or it would cover what the person came for; it
 * opens again once the mouse has left and come back. Pinned, it stays open and the page makes
 * room. Hidden on phones. */
export function Sidebar({ pinned, onTogglePin }: { pinned: boolean; onTogglePin: () => void }) {
  const [folded, setFolded] = useState(false);
  const label = cn(
    "transition-opacity duration-150",
    !pinned && "opacity-0 group-has-focus-visible/side:opacity-100",
    !pinned && !folded && "group-hover/side:opacity-100",
  );
  const Icon = pinned ? PanelLeftClose : PanelLeftOpen;
  return (
    <div className={cn("hidden shrink-0 md:block", pinned ? "w-56" : "w-14")}>
      <div
        onPointerLeave={() => {
          setFolded(false);
        }}
        className={cn(
          "group/side fixed inset-y-0 left-0 z-30 flex flex-col overflow-hidden border-r border-border bg-card transition-[width,box-shadow] duration-150",
          pinned ? "w-56" : "w-14 has-focus-visible:w-56 has-focus-visible:shadow-xl",
          !pinned && !folded && "hover:w-56 hover:shadow-xl",
        )}
      >
        <Brand labelClassName={label} />
        <SectionLinks
          labelClassName={label}
          onNavigate={() => {
            setFolded(true);
          }}
        />
        <button
          type="button"
          aria-pressed={pinned}
          onClick={onTogglePin}
          className="mx-2 mt-auto mb-2 flex h-10 items-center gap-3 rounded-md px-3 text-sm whitespace-nowrap text-muted-foreground transition-colors duration-150 outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Icon aria-hidden className="size-4 shrink-0" />
          <span className={label}>Keep sidebar open</span>
        </button>
      </div>
    </div>
  );
}

export function Brand({ labelClassName }: { labelClassName?: string }) {
  return (
    <div className="flex h-14 shrink-0 items-center gap-3 border-b border-border px-3.5 whitespace-nowrap">
      <Mascot className="size-7" />
      <span className={cn("font-semibold", labelClassName)}>dbsay</span>
    </div>
  );
}
