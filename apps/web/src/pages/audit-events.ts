import type { BadgeTone } from "@/components/ui/badge";

type Shown = { text: string; tone: BadgeTone };

/** Every action the API records (LLD 15), in words, grouped as the filter shows them. */
export const ACTION_GROUPS: { name: string; actions: Record<string, Shown> }[] = [
  {
    name: "Changes to data",
    actions: {
      previewed: { text: "Change proposed", tone: "warning" },
      approved: { text: "Change approved", tone: "accent" },
      executed: { text: "Change made", tone: "success" },
      rejected: { text: "Change rejected", tone: "neutral" },
      rolled_back: { text: "Change rolled back", tone: "danger" },
    },
  },
  {
    name: "Queries",
    actions: {
      "sql.run": { text: "SQL run", tone: "neutral" },
      "dashboard.run": { text: "Dashboard chart read", tone: "neutral" },
    },
  },
  {
    name: "Connections",
    actions: {
      "connection.created": { text: "Database connected", tone: "success" },
      "connection.deleted": { text: "Connection deleted", tone: "danger" },
      "ingestion.started": { text: "Schema read", tone: "neutral" },
      "permissions.changed": { text: "Table permissions changed", tone: "warning" },
    },
  },
  {
    name: "Schema and glossary",
    actions: {
      "schema.table_edited": { text: "Description edited", tone: "neutral" },
      "schema.relationship_decided": { text: "Link decided", tone: "neutral" },
      "glossary.term_saved": { text: "Term saved", tone: "neutral" },
      "glossary.term_removed": { text: "Term removed", tone: "neutral" },
      "verified_query.saved": { text: "Verified query saved", tone: "neutral" },
      "verified_query.removed": { text: "Verified query removed", tone: "neutral" },
    },
  },
  {
    name: "Dashboards",
    actions: {
      "dashboard.shared": { text: "Dashboard shared", tone: "accent" },
      "dashboard.unshared": { text: "Dashboard made private", tone: "neutral" },
      "dashboard.deleted": { text: "Dashboard deleted", tone: "danger" },
    },
  },
  {
    name: "Members",
    actions: {
      "member.invited": { text: "Invite created", tone: "neutral" },
      "member.invite_withdrawn": { text: "Invite withdrawn", tone: "neutral" },
      "member.joined": { text: "Member joined", tone: "success" },
      "member.role_changed": { text: "Role changed", tone: "warning" },
      "member.removed": { text: "Member removed", tone: "danger" },
    },
  },
];

/** An action added to the API later shows under its own name. */
export function shownAs(action: string): Shown {
  const known = ACTION_GROUPS.map(({ actions }) => actions[action]).find((found) => found !== undefined);
  return known ?? { text: action, tone: "neutral" };
}

/** One line that says what the event was about, for reading down the list. */
export function summaryOf(details: Record<string, unknown>): string {
  if (typeof details.sql === "string") {
    const outcome = details.outcome as { affected_rows?: unknown } | null | undefined;
    const rows = outcome?.affected_rows;
    return `${details.sql}${typeof rows === "number" ? ` (${rows.toLocaleString()} ${rows === 1 ? "row" : "rows"})` : ""}`;
  }
  return Object.entries(details)
    .filter(([, value]) => value !== null && value !== "")
    .map(([name, value]) => `${labelOf(name)}: ${textOf(value)}`)
    .join(", ");
}

export function labelOf(name: string): string {
  return name.replaceAll("_", " ");
}

export function textOf(value: unknown): string {
  if (Array.isArray(value)) {
    return value.map(textOf).join(", ") || "none";
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}
