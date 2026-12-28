import * as Dialog from "@radix-ui/react-dialog";
import { Menu } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { SectionLinks } from "@/shell/SectionLinks";
import { Brand } from "@/shell/Sidebar";

/** The sidebar's links as a drawer, for screens too narrow to keep it beside the page. */
export function PhoneMenu() {
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger asChild>
        <Button variant="ghost" size="icon" aria-label="Open the menu" className="md:hidden">
          <Menu />
        </Button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed inset-y-0 left-0 z-50 w-64 animate-enter border-r border-border bg-card outline-none"
        >
          <Dialog.Title className="sr-only">Menu</Dialog.Title>
          <Brand />
          <SectionLinks
            onNavigate={() => {
              setOpen(false);
            }}
          />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
