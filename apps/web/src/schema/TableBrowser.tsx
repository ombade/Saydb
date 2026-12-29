import { Search, ShieldAlert } from "lucide-react";
import { type ReactNode, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Table } from "@/connections/knowledge";
import { cn } from "@/lib/utils";

/** Every table on the left, found by its name or a column's; the open one on the right. */
export function TableBrowser({
  tables,
  current,
  onOpen,
  children,
}: {
  tables: Table[];
  current: string | null;
  onOpen: (ref: string) => void;
  children: ReactNode;
}) {
  const [search, setSearch] = useState("");
  const wanted = search.trim().toLowerCase();
  const found = tables.filter(
    ({ ref, columns }) =>
      ref.toLowerCase().includes(wanted) || columns.some(({ name }) => name.toLowerCase().includes(wanted)),
  );
  return (
    <div className="grid items-start gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-2 lg:sticky lg:top-20">
        <div className="relative">
          <Search aria-hidden className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
          <Input
            type="search"
            aria-label="Find a table or column"
            placeholder="Find a table or column"
            value={search}
            className="pl-9"
            onChange={(event) => {
              setSearch(event.target.value);
            }}
          />
        </div>
        <ul aria-label="Tables" className="flex max-h-72 flex-col gap-0.5 overflow-y-auto rounded-xl border border-border bg-card p-1.5 text-sm lg:max-h-[calc(100vh-12rem)]">
          {found.map((table) => (
            <li key={table.ref}>
              <button
                type="button"
                aria-current={table.ref === current || undefined}
                onClick={() => {
                  onOpen(table.ref);
                }}
                className={cn(
                  "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left outline-none transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring",
                  table.ref === current && "bg-primary/10 font-medium text-primary",
                )}
              >
                <span className="min-w-0 flex-1 truncate">{table.ref}</span>
                {table.columns.some(({ pii }) => pii !== "none") ? (
                  <ShieldAlert role="img" aria-label="has personal data" className="size-3.5 shrink-0 text-warning" />
                ) : null}
              </button>
            </li>
          ))}
          {found.length === 0 ? <li className="px-2.5 py-1.5 text-muted-foreground">Nothing has that name.</li> : null}
        </ul>
      </div>
      {children}
    </div>
  );
}
