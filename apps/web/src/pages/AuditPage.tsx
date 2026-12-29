import { useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap } from "@/api/client";
import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { useMembers } from "@/members/queries";

const PAGE = 50;
const ACTIONS = [
  "approved",
  "executed",
  "rejected",
  "previewed",
  "rolled_back",
  "connection.created",
  "connection.deleted",
  "ingestion.started",
  "permissions.changed",
  "schema.table_edited",
  "schema.relationship_decided",
  "glossary.term_saved",
  "glossary.term_removed",
  "verified_query.saved",
  "verified_query.removed",
  "sql.run",
  "dashboard.run",
  "dashboard.shared",
  "dashboard.unshared",
  "dashboard.deleted",
  "member.invited",
  "member.invite_withdrawn",
  "member.joined",
  "member.role_changed",
  "member.removed",
];

/** The audit log, newest first. Write events carry the state the request moved to. */
export function AuditPage() {
  const admin = useIsAdmin();
  const [action, setAction] = useState("");
  const members = useMembers(admin);
  const events = useInfiniteQuery({
    queryKey: ["audit", action],
    enabled: admin,
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/v1/audit", {
          params: { query: { action: action || undefined, before: pageParam, limit: PAGE } },
        }),
      ),
    getNextPageParam: (last) => (last.length === PAGE ? last[last.length - 1]?.id : undefined),
  });
  if (!admin) {
    return <p className="text-sm text-muted-foreground">Only admins see the audit log.</p>;
  }
  const names = new Map(members.data?.map((member) => [member.user_id, member.name]) ?? []);
  const rows = events.data?.pages.flat() ?? [];
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">Audit log</h1>
      <div className="flex items-center gap-2 text-sm">
        <label htmlFor="audit-action">Action</label>
        <select
          id="audit-action"
          className="rounded-md border border-input bg-background px-2 py-1"
          value={action}
          onChange={(event) => {
            setAction(event.target.value);
          }}
        >
          <option value="">all</option>
          {ACTIONS.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>
      {events.isError ? <ErrorNote error={events.error} /> : null}
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-muted-foreground">
          <tr>
            <th className="py-1 font-medium">When</th>
            <th className="py-1 font-medium">Who</th>
            <th className="py-1 font-medium">Action</th>
            <th className="py-1 font-medium">Subject</th>
            <th className="py-1 font-medium">Details</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((event) => (
            <tr key={event.id} className="border-t border-border align-top">
              <td className="py-1 whitespace-nowrap">{new Date(event.at).toLocaleString()}</td>
              <td className="py-1">{names.get(event.actor) ?? event.actor.slice(0, 8)}</td>
              <td className="py-1">{event.action}</td>
              <td className="py-1 font-mono text-xs">{event.subject?.slice(0, 8) ?? ""}</td>
              <td className="max-w-xl py-1 font-mono text-xs break-words text-muted-foreground">
                {detailText(event.details)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 && events.isSuccess ? (
        <p className="text-sm text-muted-foreground">Nothing recorded yet.</p>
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

/** Write events carry the whole request; the statement and its row count are what a reader
 * scans for. Other events are small enough to show as they are. */
export function detailText(details: Record<string, unknown>): string {
  if (typeof details.sql === "string") {
    const outcome = details.outcome as { affected_rows?: unknown } | null | undefined;
    const rows = typeof outcome?.affected_rows === "number" ? ` (${outcome.affected_rows.toString()} rows)` : "";
    return `${details.sql}${rows}`;
  }
  return Object.keys(details).length > 0 ? JSON.stringify(details) : "";
}
