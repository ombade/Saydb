import { CircleCheck, X } from "lucide-react";
import { useEffect } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router";

import { IconButton } from "@/components/ui/icon-button";

const SHOWN_MS = 10_000;

/** Looks like a toast. The shared toasts hold only text, and this one needs a link. */
export function AddedNotice({
  dashboard,
  onClose,
}: {
  dashboard: { id: string; title: string } | null;
  onClose: () => void;
}) {
  useEffect(() => {
    if (dashboard) {
      const timer = window.setTimeout(onClose, SHOWN_MS);
      return () => {
        window.clearTimeout(timer);
      };
    }
  }, [dashboard, onClose]);
  return createPortal(
    <div role="status" className="fixed right-4 bottom-4 left-4 z-50 flex justify-end empty:hidden sm:left-auto">
      {dashboard ? (
        <div className="flex animate-enter items-center gap-2 rounded-md border border-border bg-popover py-1 pr-1 pl-3 text-sm shadow-lg">
          <CircleCheck aria-hidden className="size-4 shrink-0 text-success" />
          <span className="wrap-anywhere">Added to “{dashboard.title}”</span>
          <Link to={`/dashboards/${dashboard.id}`} className="px-1 font-medium text-primary underline">
            Open
          </Link>
          <IconButton label="Dismiss" onClick={onClose}>
            <X />
          </IconButton>
        </div>
      ) : null}
    </div>,
    document.body,
  );
}
