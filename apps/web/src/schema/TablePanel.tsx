import { KeyRound, Link2, MessageCircleQuestion, ShieldAlert, SquareTerminal } from "lucide-react";
import { Link } from "react-router";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { Relationship, Table } from "@/connections/knowledge";
import { TableDescription } from "@/connections/TableDescription";
import { firstQuery } from "@/schema/first-query";

/** One table: what it is, its columns, what it links to, and what to do with it next. */
export function TablePanel({
  connectionId,
  dialect,
  table,
  links,
  editable,
  onOpen,
}: {
  connectionId: string;
  dialect: string;
  table: Table;
  /** Every link that counts, of the whole schema. */
  links: Relationship[];
  editable: boolean;
  onOpen: (ref: string) => void;
}) {
  const parts = table.ref.split(".");
  const name = parts.at(-1) ?? table.ref;
  const linked = links.filter(({ source, target }) => source === table.ref || target === table.ref);
  return (
    <article aria-label={`Table ${name}`} className="flex min-w-0 flex-col gap-5 rounded-xl border border-border bg-card p-5 text-sm">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-lg font-semibold wrap-anywhere">{name}</h3>
          <p className="text-muted-foreground">
            {table.kind}
            {parts.length > 1 ? ` in ${parts.slice(0, -1).join(".")}` : ""}
            {table.row_estimate === null ? "" : `, about ${table.row_estimate.toLocaleString()} rows`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button asChild size="sm">
            <Link to={`/c/${connectionId}`} state={{ question: `Show me 10 rows from ${name.replaceAll("_", " ")}` }}>
              <MessageCircleQuestion aria-hidden />
              Ask for 10 rows
            </Link>
          </Button>
          <Button asChild size="sm" variant="secondary">
            <Link to={`/c/${connectionId}/sql`} state={{ sql: firstQuery(table, dialect) }}>
              <SquareTerminal aria-hidden />
              Open in the editor
            </Link>
          </Button>
        </div>
      </header>
      <TableDescription key={table.ref} connectionId={connectionId} table={table} editable={editable} />
      <Columns table={table} links={linked} onOpen={onOpen} />
      {linked.length > 0 ? (
        <section aria-label="Links">
          <h4 className="font-medium">Links</h4>
          <ul className="mt-2 flex flex-wrap gap-2">
            {linked.map((link) => {
              const out = link.source === table.ref;
              const other = out ? link.target : link.source;
              return (
                <li key={link.id}>
                  <button
                    type="button"
                    onClick={() => {
                      onOpen(other);
                    }}
                    className="flex items-center gap-1.5 rounded-full border border-border px-3 py-1 outline-none transition-colors hover:border-primary hover:text-primary focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <Link2 aria-hidden className="size-3.5" />
                    {out ? "to" : "from"} {other.split(".").at(-1)}
                    {link.kind === "inferred" ? <span className="text-xs text-muted-foreground">(inferred)</span> : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}
    </article>
  );
}

function Columns({ table, links, onOpen }: { table: Table; links: Relationship[]; onOpen: (ref: string) => void }) {
  return (
    // Focusable, because it scrolls sideways on a phone.
    <div tabIndex={0} role="group" aria-label="Columns" className="overflow-x-auto outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <table className="w-full text-left text-xs">
        <thead className="text-muted-foreground">
          <tr>
            <th scope="col" className="py-1.5 pr-3 font-medium">
              Column
            </th>
            <th scope="col" className="py-1.5 pr-3 font-medium">
              Type
            </th>
            <th scope="col" className="py-1.5 font-medium">
              About
            </th>
          </tr>
        </thead>
        <tbody>
          {table.columns.map((column) => {
            const link = links.find(
              ({ source, source_columns }) => source === table.ref && source_columns.includes(column.name),
            );
            return (
              <tr key={column.name} className="border-t border-border transition-colors hover:bg-muted/60">
                <td className="py-1.5 pr-3 font-mono whitespace-nowrap">{column.name}</td>
                <td className="py-1.5 pr-3 font-mono whitespace-nowrap text-muted-foreground">
                  {column.data_type}
                  {column.nullable ? "" : " not null"}
                </td>
                <td className="py-1.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {table.primary_key.includes(column.name) ? (
                      <Badge tone="accent">
                        <KeyRound aria-hidden />
                        key
                      </Badge>
                    ) : null}
                    {link ? (
                      <button
                        type="button"
                        onClick={() => {
                          onOpen(link.target);
                        }}
                        className="rounded underline underline-offset-2 outline-none hover:text-primary focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        to {link.target.split(".").at(-1)}
                      </button>
                    ) : null}
                    {column.pii === "none" ? null : (
                      <Badge tone="warning">
                        <ShieldAlert aria-hidden />
                        personal data: {column.pii}
                      </Badge>
                    )}
                    {column.comment ? <span className="text-muted-foreground">{column.comment}</span> : null}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
