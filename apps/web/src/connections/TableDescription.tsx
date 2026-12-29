import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { type Table, useEditDescription } from "@/connections/knowledge";

/** What a table is for. Admins can rewrite it. */
export function TableDescription({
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
