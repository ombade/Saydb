import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { type ReactNode, useRef } from "react";

import { IconButton } from "@/components/ui/icon-button";
import { usePageRoot } from "@/dashboards/page/PageRoot";
import { cn } from "@/lib/utils";

/** A dialog over the dashboard. Render it only while it is open. */
export function Modal({
  title,
  description,
  wide = false,
  onClose,
  children,
}: {
  title: string;
  description?: ReactNode;
  wide?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const root = usePageRoot();
  const opener = useRef<Element | null>(null);
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) {
          onClose();
        }
      }}
    >
      <Dialog.Portal container={root}>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content
          {...(description ? {} : { "aria-describedby": undefined })}
          onOpenAutoFocus={() => {
            opener.current = document.activeElement;
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (opener.current instanceof HTMLElement) {
              opener.current.focus();
            }
          }}
          className={cn(
            "fixed inset-x-4 top-[10vh] z-50 mx-auto flex max-h-[80vh] animate-enter flex-col gap-4 overflow-y-auto rounded-2xl border border-border bg-popover p-5 text-sm shadow-xl outline-none",
            wide ? "max-w-4xl" : "max-w-md",
          )}
        >
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <Dialog.Title className="text-lg font-semibold wrap-anywhere">{title}</Dialog.Title>
              {description ? (
                <Dialog.Description className="mt-1 text-muted-foreground">
                  {description}
                </Dialog.Description>
              ) : null}
            </div>
            <Dialog.Close asChild>
              <IconButton label="Close">
                <X />
              </IconButton>
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
