import { useIsFetching } from "@tanstack/react-query";
import {
  Copy,
  Database,
  FileDown,
  Lock,
  Maximize,
  Minimize,
  Pencil,
  Redo2,
  RefreshCw,
  Trash2,
  Undo2,
  Users,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useNavigate } from "react-router";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { useToast } from "@/components/ui/toast";
import { DeleteDialog } from "@/dashboards/page/DeleteDialog";
import { MenuItem, OptionsMenu } from "@/dashboards/page/MenuParts";
import { SharingDialog } from "@/dashboards/page/SharingDialog";
import { TitleForm } from "@/dashboards/page/TitleForm";
import { useReadAt } from "@/dashboards/page/useReadAt";
import { useCopyDashboard, useRefreshCharts } from "@/dashboards/queries";
import type { Dashboard } from "@/dashboards/types";
import { cn } from "@/lib/utils";

export function Header({
  dashboard,
  title,
  status,
  history,
  fullScreen,
  onRename,
  onBeforeCopy,
  onPrint,
  onDeleted,
}: {
  dashboard: Dashboard;
  title: string;
  /** Whether it is saved; null for someone who may only look. */
  status: ReactNode;
  /** Undo and redo; null for someone who may only look, and each null with nothing to undo. */
  history: { undo: (() => void) | null; redo: (() => void) | null } | null;
  fullScreen: { active: boolean; toggle: (() => void) | null };
  onRename: (title: string) => void;
  /** Resolves with false if the latest changes couldn't be saved, so a copy would miss them. */
  onBeforeCopy: () => Promise<boolean>;
  onPrint: () => void;
  onDeleted: () => void;
}) {
  const { id, mine, shared, can_edit: canEdit } = dashboard;
  const [open, setOpen] = useState<"sharing" | "delete" | null>(null);
  const navigate = useNavigate();
  const notify = useToast();
  const copy = useCopyDashboard();
  const refresh = useRefreshCharts(id);
  const reading = useIsFetching({ queryKey: ["chart", id] }) > 0;
  const makeCopy = async () => {
    try {
      if (!(await onBeforeCopy())) {
        notify("Your latest changes aren't saved yet, so the copy would miss them", { failed: true });
        return;
      }
      const made = await copy.mutateAsync(id);
      await navigate(`/dashboards/${made.id}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "The dashboard wasn't copied", { failed: true });
    }
  };
  const close = () => {
    setOpen(null);
  };
  return (
    <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
      <div className="min-w-0 flex-1 basis-72">
        <Title title={title} onRename={canEdit ? onRename : null} />
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <Badge tone={shared ? "accent" : "neutral"}>
            {shared ? <Users aria-hidden /> : <Lock aria-hidden />}
            {shared ? "Shared" : "Private"}
          </Badge>
          <span className="flex items-center gap-1">
            <Database aria-hidden className="size-3.5" />
            {dashboard.connection_name}
          </span>
          {mine ? null : <span>By {dashboard.owner_name}</span>}
          <ReadAt dashboardId={id} />
          <span className="print:hidden">{status}</span>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1 print:hidden">
        {history ? (
          <>
            <IconButton label="Undo" disabled={!history.undo} onClick={() => history.undo?.()}>
              <Undo2 />
            </IconButton>
            <IconButton label="Redo" disabled={!history.redo} onClick={() => history.redo?.()}>
              <Redo2 />
            </IconButton>
          </>
        ) : null}
        <Button variant="secondary" size="sm" disabled={reading} onClick={() => void refresh()}>
          <RefreshCw aria-hidden className={cn(reading && "animate-spin")} />
          Refresh
        </Button>
        {mine ? (
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              setOpen("sharing");
            }}
          >
            {shared ? <Lock aria-hidden /> : <Users aria-hidden />}
            {shared ? "Stop sharing" : "Share"}
          </Button>
        ) : null}
        {canEdit ? null : (
          <Button variant="secondary" size="sm" loading={copy.isPending} onClick={() => void makeCopy()}>
            {copy.isPending ? null : <Copy aria-hidden />}
            Make a copy
          </Button>
        )}
        {fullScreen.toggle ? (
          <IconButton
            label={fullScreen.active ? "Leave full screen" : "Full screen"}
            onClick={fullScreen.toggle}
          >
            {fullScreen.active ? <Minimize /> : <Maximize />}
          </IconButton>
        ) : null}
        <OptionsMenu label="More options">
          {canEdit ? (
            <MenuItem Icon={Copy} disabled={copy.isPending} onSelect={() => void makeCopy()}>
              Make a copy
            </MenuItem>
          ) : null}
          <MenuItem Icon={FileDown} onSelect={onPrint}>
            Save as PDF
          </MenuItem>
          {canEdit ? (
            <MenuItem
              Icon={Trash2}
              danger
              onSelect={() => {
                setOpen("delete");
              }}
            >
              Delete
            </MenuItem>
          ) : null}
        </OptionsMenu>
      </div>
      {open === "sharing" ? <SharingDialog id={id} shared={shared} onClose={close} /> : null}
      {open === "delete" ? (
        <DeleteDialog id={id} title={title} shared={shared} onDeleted={onDeleted} onClose={close} />
      ) : null}
    </div>
  );
}

const HEADING = "text-2xl font-semibold tracking-tight wrap-anywhere";

function Title({ title, onRename }: { title: string; onRename: ((title: string) => void) | null }) {
  const [renaming, setRenaming] = useState(false);
  if (!onRename) {
    return <h1 className={HEADING}>{title}</h1>;
  }
  return (
    <>
      <h1 className={cn(HEADING, renaming && "sr-only")}>
        <button
          type="button"
          title="Rename"
          tabIndex={renaming ? -1 : undefined}
          className="group/title -mx-1.5 rounded-md px-1.5 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
          onClick={() => {
            setRenaming(true);
          }}
        >
          {title}
          <Pencil
            aria-hidden
            className="ml-2 inline size-4 text-muted-foreground opacity-0 group-hover/title:opacity-100 group-focus-visible/title:opacity-100 print:hidden"
          />
        </button>
      </h1>
      {renaming ? (
        <TitleForm
          title={title}
          label="Title of the dashboard"
          className="h-10 max-w-xl text-xl font-semibold"
          onDone={(next) => {
            setRenaming(false);
            if (next) {
              onRename(next);
            }
          }}
        />
      ) : null}
    </>
  );
}

function ReadAt({ dashboardId }: { dashboardId: string }) {
  const readAt = useReadAt(dashboardId);
  if (readAt === 0) {
    return null;
  }
  const when = new Date(readAt);
  const today = when.toDateString() === new Date().toDateString();
  const time = when.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return <span>Read {today ? "" : `on ${when.toLocaleDateString()} `}at {time}</span>;
}
