import * as Menu from "@radix-ui/react-dropdown-menu";
import { Copy, Ellipsis, ExternalLink, type LucideIcon, Lock, Trash2, Users } from "lucide-react";
import { useRef } from "react";
import { useNavigate } from "react-router";

import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toast";
import { useCopyDashboard, useShareDashboard } from "@/dashboards/queries";
import type { DashboardSummary } from "@/dashboards/types";
import { cn } from "@/lib/utils";

/** What can be done with a dashboard from the list. Only what this person may do is there. */
export function CardMenu({
  dashboard,
  onDelete,
}: {
  dashboard: DashboardSummary;
  /** Gets the menu's button, for the focus to go back to. */
  onDelete: (opener: HTMLElement | null) => void;
}) {
  const { id, title, shared } = dashboard;
  const button = useRef<HTMLButtonElement>(null);
  const navigate = useNavigate();
  const notify = useToast();
  const copy = useCopyDashboard();
  const share = useShareDashboard();
  const failed = (error: Error) => {
    notify(error.message, { failed: true });
  };
  return (
    <Menu.Root>
      <Menu.Trigger asChild>
        <Button
          ref={button}
          variant="ghost"
          size="icon"
          aria-label={`Options for ${title}`}
          loading={copy.isPending || share.isPending}
          className="relative z-10 -mr-2"
        >
          {copy.isPending || share.isPending ? null : <Ellipsis />}
        </Button>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          align="end"
          className="z-50 min-w-44 animate-enter rounded-md border border-border bg-popover p-1 text-sm shadow-lg"
        >
          <Item Icon={ExternalLink} onSelect={() => void navigate(`/dashboards/${id}`)}>
            Open
          </Item>
          <Item
            Icon={Copy}
            onSelect={() => {
              copy.mutate(id, {
                onSuccess: (made) => {
                  notify(`Copied. Yours is called “${made.title}”`);
                },
                onError: failed,
              });
            }}
          >
            Copy
          </Item>
          {dashboard.mine ? (
            <Item
              Icon={shared ? Lock : Users}
              onSelect={() => {
                share.mutate(
                  { id, shared: !shared },
                  {
                    onSuccess: () => {
                      notify(shared ? "Only you can see it now" : "Shared with the workspace");
                    },
                    onError: failed,
                  },
                );
              }}
            >
              {shared ? "Stop sharing" : "Share"}
            </Item>
          ) : null}
          {dashboard.can_edit ? (
            <Item
              Icon={Trash2}
              danger
              onSelect={() => {
                onDelete(button.current);
              }}
            >
              Delete
            </Item>
          ) : null}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}

function Item({
  Icon,
  danger = false,
  onSelect,
  children,
}: {
  Icon: LucideIcon;
  danger?: boolean;
  onSelect: () => void;
  children: string;
}) {
  return (
    <Menu.Item
      onSelect={onSelect}
      className={cn(
        "flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 outline-none",
        danger ? "text-destructive data-highlighted:bg-destructive/10" : "data-highlighted:bg-muted",
      )}
    >
      <Icon aria-hidden className="size-3.5" />
      {children}
    </Menu.Item>
  );
}
