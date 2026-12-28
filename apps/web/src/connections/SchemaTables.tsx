import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { type Table, useEditDescription } from "@/connections/knowledge";

/** Each table with its description and columns. Admins can rewrite the description. */
export function SchemaTables({
  connectionId,
  tables,
  editable,
}: {
  connectionId: string;
  tables: Table[];
  editable: boolean;
}) {
  return (
    <section aria-labelledby="tables">
      <h2 id="tables" className="mb-2 font-medium">
        Tables ({tables.length})
      </h2>
      <ul className="flex flex-col gap-2">
        {tables.map((table) => (
          <li key={table.ref}>
            <TableDetails connectionId={connectionId} table={table} editable={editable} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function TableDetails({
  connectionId,
  table,
  editable,
}: {
  connectionId: string;
  table: Table;
  editable: boolean;
}) {
  return (
    <details className="rounded-md border border-border bg-card text-sm">
      <summary className="cursor-pointer px-3 py-2">
        <span className="font-medium">{table.ref}</span>
        <span className="ml-2 text-muted-foreground">
          {table.kind}
          {table.row_estimate !== null ? `, about ${table.row_estimate.toLocaleString()} rows` : ""}
        </span>
      </summary>
      <div className="flex flex-col gap-3 border-t border-border p-3">
        <Description connectionId={connectionId} table={table} editable={editable} />
        <Columns table={table} />
      </div>
    </details>
  );
}

function Description({
  connectionId,
  table,
  editable,
}: {
  connectionId: string;
  table: Table;
  editable: boolean;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const edit = useEditDescription(connectionId);
  const label = `Description of ${table.ref}`;
  if (draft === null) {
    return (
      <div className="flex items-start gap-2">
        <p className={table.description ? "" : "text-muted-foreground"}>
          {table.description ?? "No description."}
          {table.description ? (
            <span className="ml-2 text-xs text-muted-foreground">({table.description_source})</span>
          ) : null}
        </p>
        {editable ? (
          <Button
            variant="ghost"
            size="sm"
            className="ml-auto"
            aria-label={`Edit description of ${table.ref}`}
            onClick={() => {
              setDraft(table.description ?? "");
            }}
          >
            Edit
          </Button>
        ) : null}
      </div>
    );
  }
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        edit.mutate(
          { table: table.ref, description: draft },
          {
            onSuccess: () => {
              setDraft(null);
            },
          },
        );
      }}
    >
      <label className="text-xs text-muted-foreground" htmlFor={`description-${table.ref}`}>
        {label}
      </label>
      <textarea
        id={`description-${table.ref}`}
        className="min-h-20 rounded-md border border-border bg-background p-2"
        value={draft}
        maxLength={2_000}
        onChange={(event) => {
          setDraft(event.target.value);
        }}
      />
      <p className="text-xs text-muted-foreground">
        Leave it empty to have the next refresh describe the table again.
      </p>
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={edit.isPending}>
          Save description
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => {
            setDraft(null);
          }}
        >
          Cancel
        </Button>
      </div>
      {edit.isError ? <ErrorNote error={edit.error} /> : null}
    </form>
  );
}

function Columns({ table }: { table: Table }) {
  return (
    <table className="w-full text-left text-xs">
      <thead className="text-muted-foreground">
        <tr>
          <th className="py-1 font-medium">Column</th>
          <th className="py-1 font-medium">Type</th>
          <th className="py-1 font-medium">Personal data</th>
          <th className="py-1 font-medium">Comment</th>
        </tr>
      </thead>
      <tbody>
        {table.columns.map((column) => (
          <tr key={column.name} className="border-t border-border">
            <td className="py-1">
              {column.name}
              {table.primary_key.includes(column.name) ? (
                <span className="ml-1 text-muted-foreground">(key)</span>
              ) : null}
            </td>
            <td className="py-1">
              {column.data_type}
              {column.nullable ? "" : " not null"}
            </td>
            <td className="py-1">{column.pii === "none" ? "" : column.pii}</td>
            <td className="py-1 text-muted-foreground">{column.comment ?? ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
