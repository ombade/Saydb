import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { type ReactNode, useRef } from "react";

import { IconButton } from "@/components/ui/icon-button";

/** A dialog opened from state rather than from a Radix trigger. Radix only knows where the focus
 * goes back to when it has a trigger, so this remembers it. */
export function Modal({
  open,
  onOpenChange,
  title,
  description,
  returnFocus,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  /** Where the focus goes on closing; by default to what had it on opening. */
  returnFocus?: () => HTMLElement | null;
  children: ReactNode;
}) {
  const opener = useRef<Element | null>(null);
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content
          onOpenAutoFocus={() => {
            opener.current = document.activeElement;
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const target = returnFocus ? returnFocus() : opener.current;
            if (target instanceof HTMLElement) {
              target.focus();
            }
          }}
          className="fixed inset-x-4 top-[12vh] z-50 mx-auto flex max-h-[80vh] max-w-md animate-enter flex-col gap-4 overflow-y-auto rounded-2xl border border-border bg-popover p-5 text-sm shadow-xl outline-none"
        >
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <Dialog.Title className="text-lg font-semibold wrap-anywhere">{title}</Dialog.Title>
              <Dialog.Description className="mt-1 text-muted-foreground">{description}</Dialog.Description>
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
