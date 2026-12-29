import { useInfiniteQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { useState } from "react";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { useMembers } from "@/members/queries";
import { ACTION_GROUPS, labelOf, shownAs, summaryOf, textOf } from "@/pages/audit-events";
import { SqlCode } from "@/sql/SqlCode";

const PAGE = 50;
const SELECT = "h-9 rounded-md border border-input bg-background px-2 text-sm";

/** The audit log, newest first. Write events carry the state the request moved to. */
export function AuditPage() {
  const admin = useIsAdmin();
  const [action, setAction] = useState("");
  const [actor, setActor] = useState("");
  const members = useMembers(admin);
  const events = useInfiniteQuery({
    queryKey: ["audit", action, actor],
    enabled: admin,
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/v1/audit", {
          params: {
            query: { action: action || undefined, actor: actor || undefined, before: pageParam, limit: PAGE },
          },
        }),
      ),
    getNextPageParam: (last) => (last.length === PAGE ? last[last.length - 1]?.id : undefined),
  });
  if (!admin) {
    return <EmptyState title="Only admins see the audit log.">Ask an admin of your workspace.</EmptyState>;
  }
  const names = new Map(members.data?.map((member) => [member.user_id, member.name]) ?? []);
  const rows = events.data?.pages.flat() ?? [];
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">Audit log</h1>
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <label className="flex flex-col gap-1">
          <span className="text-xs text-muted-foreground">Action</span>
          <select
            className={SELECT}
            value={action}
            onChange={(event) => {
              setAction(event.target.value);
            }}
          >
            <option value="">All actions</option>
            {ACTION_GROUPS.map((group) => (
              <optgroup key={group.name} label={group.name}>
                {Object.entries(group.actions).map(([name, { text }]) => (
                  <option key={name} value={name}>
                    {text}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-xs text-muted-foreground">Who</span>
          <select
            className={SELECT}
            value={actor}
            onChange={(event) => {
              setActor(event.target.value);
            }}
          >
            <option value="">Everyone</option>
            {members.data?.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.name ?? member.user_id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        {action || actor ? (
          <Button
            variant="ghost"
            onClick={() => {
              setAction("");
              setActor("");
            }}
          >
            Clear
          </Button>
        ) : null}
      </div>
      {events.isError ? <ErrorNote error={events.error} /> : null}
      {events.isPending ? <Skeleton /> : null}
      {rows.length > 0 ? (
        <div className="relative overflow-x-auto rounded-lg border border-border bg-card">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border text-xs text-muted-foreground">
              <tr>
                <th className="w-8 py-2">
                  <span className="sr-only">Details</span>
                </th>
                <th className="py-2 pr-4 font-medium">When</th>
                <th className="py-2 pr-4 font-medium">Who</th>
                <th className="py-2 pr-4 font-medium">Action</th>
                <th className="py-2 pr-4 font-medium">What</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((event) => (
                <EventRows key={event.id} event={event} who={names.get(event.actor) ?? event.actor.slice(0, 8)} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {rows.length === 0 && events.isSuccess ? (
        <EmptyState title={action || actor ? "Nothing matches." : "Nothing recorded yet."}>
          Who connected, changed, shared or ran something, and when, shows here.
        </EmptyState>
      ) : null}
      {events.hasNextPage ? (
        <div>
          <Button
            size="sm"
            variant="secondary"
            disabled={events.isFetchingNextPage}
            onClick={() => {
              void events.fetchNextPage();
            }}
          >
            Older
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/** The event, and below it everything recorded about it once opened. */
function EventRows({ event, who }: { event: components["schemas"]["AuditEvent"]; who: string }) {
  const [open, setOpen] = useState(false);
  const { text, tone } = shownAs(event.action);
  const { sql, ...others } = event.details;
  const facts = Object.entries({ subject: event.subject, ...others }).filter(([, value]) => value !== null);
  const id = `event-${event.id}`;
  return (
    <>
      <tr className="border-t border-border transition-colors duration-150 first:border-t-0 hover:bg-muted/50">
        <td className="py-1 pl-1">
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Details of ${text}, ${who}`}
            aria-expanded={open}
            aria-controls={open ? id : undefined}
            onClick={() => {
              setOpen(!open);
            }}
          >
            <ChevronRight className={cn("transition-transform duration-150", open && "rotate-90")} />
          </Button>
        </td>
        <td className="py-2 pr-4 whitespace-nowrap text-muted-foreground">{new Date(event.at).toLocaleString()}</td>
        <td className="py-2 pr-4">
          <span className="flex items-center gap-2 whitespace-nowrap">
            <Avatar name={who} className="size-6 text-[10px]" />
            {who}
          </span>
        </td>
        <td className="py-2 pr-4">
          <Badge tone={tone}>{text}</Badge>
        </td>
        <td className="w-full max-w-0 truncate py-2 pr-4 text-xs text-muted-foreground">{summaryOf(event.details)}</td>
      </tr>
      {open ? (
        <tr id={id}>
          <td />
          <td colSpan={4} className="pr-4 pb-4">
            <div className="flex animate-enter flex-col gap-3">
              {typeof sql === "string" ? (
                <SqlCode sql={sql} className="rounded-md border border-border bg-muted/50 p-3" />
              ) : null}
              <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-xs">
                {facts.map(([name, value]) => (
                  <div key={name} className="contents">
                    <dt className="text-muted-foreground">{labelOf(name)}</dt>
                    <dd className="min-w-0 font-mono break-words">{textOf(value)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          </td>
        </tr>
      ) : null}
    </>
  );
}
