import { Database, Link2, ShieldAlert, Table2 } from "lucide-react";

import type { Schema } from "@/connections/knowledge";
import { linksBetween } from "@/schema/graph";

/** The database at a glance, from the stored schema: no query and no model call. */
export function SchemaOverview({ schema, onOpen }: { schema: Schema; onOpen: (ref: string) => void }) {
  const { tables, relationships } = schema;
  const rows = tables.reduce((sum, table) => sum + (table.row_estimate ?? 0), 0);
  const personal = tables.filter((table) => table.columns.some(({ pii }) => pii !== "none"));
  const biggest = tables
    .filter((table) => table.kind === "table" && (table.row_estimate ?? 0) > 0)
    .sort((left, right) => (right.row_estimate ?? 0) - (left.row_estimate ?? 0))
    .slice(0, 5);
  const most = biggest[0]?.row_estimate ?? 1;
  const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
  const figures = [
    { Icon: Table2, name: "Tables and views", value: tables.length.toLocaleString() },
    { Icon: Database, name: "Rows, about", value: compact.format(rows) },
    { Icon: Link2, name: "Links", value: linksBetween(tables, relationships).length.toLocaleString() },
    { Icon: ShieldAlert, name: "With personal data", value: personal.length.toLocaleString() },
  ];
  return (
    <section aria-label="Overview" className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <dl className="grid grid-cols-2 gap-4">
        {figures.map(({ Icon, name, value }) => (
          <div key={name} className="rounded-xl border border-border bg-card p-4">
            <dt className="flex items-center gap-2 text-sm text-muted-foreground">
              <Icon aria-hidden className="size-4 text-primary" />
              {name}
            </dt>
            <dd className="mt-1 text-2xl font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="rounded-xl border border-border bg-card p-4 text-sm">
        <h3 className="text-muted-foreground">Largest tables</h3>
        {biggest.length === 0 ? <p className="mt-2">No row estimates yet.</p> : null}
        <ul className="mt-2 flex flex-col gap-1">
          {biggest.map((table) => (
            <li key={table.ref}>
              <button
                type="button"
                onClick={() => {
                  onOpen(table.ref);
                }}
                className="relative flex w-full items-center justify-between gap-3 overflow-hidden rounded-md px-2 py-1 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span
                  aria-hidden
                  className="absolute inset-y-0 left-0 rounded-md bg-primary/15"
                  style={{ width: `${((table.row_estimate ?? 0) / most) * 100}%` }}
                />
                <span className="relative truncate font-medium">{table.ref.split(".").at(-1)}</span>
                <span className="relative text-muted-foreground tabular-nums">
                  {table.row_estimate?.toLocaleString()}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
