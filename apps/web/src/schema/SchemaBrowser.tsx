import { useMemo, useState } from "react";
import { useSearchParams } from "react-router";

import type { Relationship, Schema } from "@/connections/knowledge";
import type { ConnectionDetail } from "@/connections/queries";
import { cn } from "@/lib/utils";
import { Diagram } from "@/schema/Diagram";
import { busiest, linksBetween, MAX_BOXES, neighbours } from "@/schema/graph";
import { SchemaOverview } from "@/schema/SchemaOverview";
import { TableBrowser } from "@/schema/TableBrowser";
import { TablePanel } from "@/schema/TablePanel";

const VIEWS = [
  { id: "tables", name: "List" },
  { id: "diagram", name: "Diagram" },
] as const;

/** The tables of a database, as a list or as a diagram. The view and the open table are in the
 * address (`?view=`, `?table=`), so they can be bookmarked. */
export function SchemaBrowser({
  connection,
  schema,
  editable,
}: {
  connection: ConnectionDetail;
  schema: Schema;
  editable: boolean;
}) {
  const [params, setParams] = useSearchParams();
  const { tables, relationships } = schema;
  const links = useMemo(() => linksBetween(tables, relationships), [tables, relationships]);
  const view = params.get("view") === "diagram" ? "diagram" : "tables";
  const picked = tables.find(({ ref }) => ref === params.get("table"));
  const shown = picked ?? (view === "tables" ? tables[0] : undefined);
  const set = (name: string, value: string) => {
    setParams(
      (old) => {
        old.set(name, value);
        return old;
      },
      { replace: true, preventScrollReset: true },
    );
  };
  const open = (ref: string) => {
    set("table", ref);
  };
  const panel = shown ? (
    <TablePanel
      connectionId={connection.id}
      dialect={connection.dialect}
      table={shown}
      links={links}
      editable={editable}
      onOpen={open}
    />
  ) : null;
  return (
    <>
      <SchemaOverview schema={schema} onOpen={open} />
      <section aria-labelledby="tables" className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="tables" className="text-lg font-semibold">
            Tables ({tables.length})
          </h2>
          <div role="group" aria-label="View" className="flex rounded-lg border border-border bg-card p-1 text-sm">
            {VIEWS.map(({ id, name }) => (
              <button
                key={id}
                type="button"
                aria-pressed={id === view}
                onClick={() => {
                  set("view", id);
                }}
                className={cn(
                  "rounded-md px-3 py-1 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring",
                  id === view ? "bg-primary/10 font-medium text-primary" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {name}
              </button>
            ))}
          </div>
        </div>
        {view === "tables" ? (
          <TableBrowser tables={tables} current={shown?.ref ?? null} onOpen={open}>
            {panel}
          </TableBrowser>
        ) : (
          <>
            <DiagramView schema={schema} links={links} name={connection.name} current={picked?.ref ?? null} onOpen={open} />
            {panel}
          </>
        )}
      </section>
    </>
  );
}

function DiagramView({
  schema: { tables },
  links,
  name,
  current,
  onOpen,
}: {
  schema: Schema;
  links: Relationship[];
  name: string;
  current: string | null;
  onOpen: (ref: string) => void;
}) {
  const large = tables.length > MAX_BOXES;
  const [close, setClose] = useState(large);
  const middle = current ?? (large ? busiest(tables, links) : null);
  const focused = close && middle !== null;
  const { boxes, lines } = useMemo(() => {
    if (!focused) {
      return { boxes: tables, lines: links };
    }
    const near = neighbours(middle, links);
    const boxes = tables.filter(({ ref }) => near.has(ref)).slice(0, MAX_BOXES);
    return { boxes, lines: linksBetween(boxes, links) };
  }, [tables, links, focused, middle]);
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
        <p>Point at a table to see what it links to. Click it for its columns.</p>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={focused}
            disabled={middle === null || large}
            onChange={(event) => {
              setClose(event.target.checked);
            }}
          />
          Only {middle ? (middle.split(".").at(-1) ?? middle) : "the open table"} and its links
        </label>
      </div>
      {/* A new set of boxes gets a new layout and view. */}
      <Diagram key={focused ? middle : "all"} tables={boxes} links={lines} name={name} current={current} onOpen={onOpen} />
      {large ? (
        <p className="text-sm text-muted-foreground">
          {tables.length.toLocaleString()} tables are too many to draw at once. Click a table to move on from it, or pick one in the list.
        </p>
      ) : null}
    </>
  );
}
