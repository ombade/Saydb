import { ChevronRight, KeyRound, Trash2 } from "lucide-react";
import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import type { Table } from "@/connections/knowledge";
import { cn } from "@/lib/utils";
import {
  useClearHistory,
  useDeleteSaved,
  useSavedQueries,
  useSqlHistory,
} from "@/sql/queries";

const PANELS = ["Tables", "Saved", "History"] as const;

/** Beside the editor: tables to insert, saved queries and past runs to open. */
export function SqlSide({
  connectionId,
  tables,
  onInsert,
  onOpen,
}: {
  connectionId: string;
  tables: Table[];
  onInsert: (text: string) => void;
  onOpen: (sql: string) => void;
}) {
  const [panel, setPanel] = useState<(typeof PANELS)[number]>("Tables");
  return (
    <aside aria-label="SQL helpers" className="flex max-h-80 min-h-0 flex-col rounded-lg border border-border bg-card lg:max-h-none">
      <div role="group" aria-label="Show" className="flex gap-1 border-b border-border p-2">
        {PANELS.map((name) => (
          <button
            key={name}
            type="button"
            aria-pressed={panel === name}
            onClick={() => {
              setPanel(name);
            }}
            className={cn(
              "flex-1 rounded-md px-2 py-1.5 text-sm transition-colors duration-150 outline-none focus-visible:ring-2 focus-visible:ring-ring",
              panel === name
                ? "bg-muted font-medium"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            {name}
          </button>
        ))}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-2 text-sm">
        {panel === "Tables" ? <TableTree tables={tables} onInsert={onInsert} /> : null}
        {panel === "Saved" ? <Saved connectionId={connectionId} onOpen={onOpen} /> : null}
        {panel === "History" ? <Past connectionId={connectionId} onOpen={onOpen} /> : null}
      </div>
    </aside>
  );
}

const ROW =
  "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors duration-100 outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring";

function TableTree({ tables, onInsert }: { tables: Table[]; onInsert: (text: string) => void }) {
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const wanted = search.trim().toLowerCase();
  const found = tables.filter(
    (table) =>
      table.ref.toLowerCase().includes(wanted) ||
      table.columns.some((column) => column.name.toLowerCase().includes(wanted)),
  );
  return (
    <div className="flex flex-col gap-2">
      <Input
        aria-label="Find a table or column"
        placeholder="Find a table or column"
        value={search}
        onChange={(event) => {
          setSearch(event.target.value);
        }}
      />
      <ul>
        {found.map((table) => (
          <li key={table.ref}>
            <div className="flex items-center">
              <button
                type="button"
                aria-expanded={open === table.ref}
                aria-label={`Columns of ${table.ref}`}
                onClick={() => {
                  setOpen(open === table.ref ? null : table.ref);
                }}
                className="rounded-md p-1.5 text-muted-foreground outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ChevronRight
                  aria-hidden
                  className={cn("size-3.5 transition-transform duration-150", open === table.ref && "rotate-90")}
                />
              </button>
              <button
                type="button"
                title={table.description ?? undefined}
                onClick={() => {
                  onInsert(table.ref);
                }}
                className={cn(ROW, "min-w-0 px-1.5 font-mono text-xs")}
              >
                <span className="truncate">{table.ref}</span>
              </button>
            </div>
            {open === table.ref ? (
              <ul className="ml-6 animate-enter border-l border-border pl-2">
                {table.columns.map((column) => (
                  <li key={column.name}>
                    <button
                      type="button"
                      onClick={() => {
                        onInsert(column.name);
                      }}
                      className={cn(ROW, "py-1 font-mono text-xs")}
                    >
                      <span className="truncate">{column.name}</span>
                      {table.primary_key.includes(column.name) ? (
                        <KeyRound aria-label="key" className="size-3 shrink-0 text-warning" />
                      ) : null}
                      <span className="ml-auto truncate text-muted-foreground">{column.data_type}</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </li>
        ))}
      </ul>
      {found.length === 0 ? <p className="p-2 text-muted-foreground">No table matches.</p> : null}
    </div>
  );
}

function Saved({ connectionId, onOpen }: { connectionId: string; onOpen: (sql: string) => void }) {
  const saved = useSavedQueries(connectionId);
  const remove = useDeleteSaved(connectionId);
  if (saved.isPending) {
    return <Skeleton />;
  }
  if (saved.isError) {
    return <ErrorNote error={saved.error} />;
  }
  if (saved.data.length === 0) {
    return <p className="p-2 text-muted-foreground">Nothing saved yet. Only you see what you save.</p>;
  }
  return (
    <>
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      <ul>
        {saved.data.map((query) => (
          <li key={query.id} className="flex items-center">
            <button
              type="button"
              onClick={() => {
                onOpen(query.sql);
              }}
              className={cn(ROW, "min-w-0")}
            >
              <span className="truncate">{query.name}</span>
            </button>
            <IconButton
              label={`Delete ${query.name}`}
              disabled={remove.isPending}
              onClick={() => {
                remove.mutate(query.id);
              }}
            >
              <Trash2 />
            </IconButton>
          </li>
        ))}
      </ul>
    </>
  );
}

function Past({ connectionId, onOpen }: { connectionId: string; onOpen: (sql: string) => void }) {
  const history = useSqlHistory(connectionId);
  const clear = useClearHistory(connectionId);
  if (history.isPending) {
    return <Skeleton />;
  }
  if (history.isError) {
    return <ErrorNote error={history.error} />;
  }
  const entries = history.data.pages.flat();
  if (entries.length === 0) {
    return <p className="p-2 text-muted-foreground">Queries you run appear here. Only you see them.</p>;
  }
  return (
    <div className="flex flex-col gap-1">
      {clear.isError ? <ErrorNote error={clear.error} /> : null}
      <ul>
        {entries.map((entry) => (
          <li key={entry.id}>
            <button
              type="button"
              onClick={() => {
                onOpen(entry.sql);
              }}
              className={cn(ROW, "flex-col items-start gap-0.5")}
            >
              <span className="line-clamp-2 font-mono text-xs break-all">{entry.sql}</span>
              <span className="text-xs text-muted-foreground">
                {new Date(entry.ran_at).toLocaleString()}
                {entry.row_count === null
                  ? `, ${entry.outcome}`
                  : `, ${entry.row_count.toLocaleString()} rows`}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {history.hasNextPage ? (
        <Button
          variant="secondary"
          size="sm"
          loading={history.isFetchingNextPage}
          onClick={() => void history.fetchNextPage()}
        >
          Older
        </Button>
      ) : null}
      <Button
        variant="ghost"
        size="sm"
        loading={clear.isPending}
        onClick={() => {
          clear.mutate();
        }}
      >
        Clear history
      </Button>
    </div>
  );
}
