import * as Menu from "@radix-ui/react-dropdown-menu";
import { Check, ChevronsUpDown, Database } from "lucide-react";
import { useMatch, useNavigate } from "react-router";

import { Button } from "@/components/ui/button";
import { useConnections } from "@/connections/queries";

/** The connection whose pages are open, and a menu to move to another one's same tab. */
export function ConnectionSwitcher() {
  const match = useMatch("/c/:connectionId/*");
  const id = match?.params.connectionId;
  const tab = match?.params["*"] ?? "";
  return id === undefined ? null : <Switcher currentId={id} tab={tab} />;
}

function Switcher({ currentId, tab }: { currentId: string; tab: string }) {
  const connections = useConnections();
  const navigate = useNavigate();
  const current = connections.data?.find((connection) => connection.id === currentId);
  if (!connections.data || !current) {
    return null;
  }
  return (
    <Menu.Root>
      <Menu.Trigger asChild>
        <Button variant="ghost" size="sm" aria-label={`Connection: ${current.name}. Switch`} className="min-w-0 shrink">
          <Database aria-hidden />
          <span className="truncate text-foreground">{current.name}</span>
          <ChevronsUpDown aria-hidden className="opacity-60" />
        </Button>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          align="start"
          sideOffset={6}
          className="z-50 max-h-80 min-w-56 animate-enter overflow-y-auto rounded-md border border-border bg-popover p-1 text-sm shadow-lg"
        >
          {connections.data.map((connection) => (
            <Menu.Item
              key={connection.id}
              onSelect={() => {
                void navigate(`/c/${connection.id}${tab ? `/${tab}` : ""}`);
              }}
              className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 outline-none data-highlighted:bg-muted"
            >
              <span className="truncate">{connection.name}</span>
              <span className="text-xs text-muted-foreground">{connection.dialect}</span>
              {connection.id === currentId ? <Check aria-label="current" className="ml-auto size-4 text-primary" /> : null}
            </Menu.Item>
          ))}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
