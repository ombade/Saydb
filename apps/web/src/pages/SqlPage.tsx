import { LayoutDashboard, Play, Save, Square } from "lucide-react";
import { type SyntheticEvent, useMemo, useRef, useState } from "react";
import { Link, useLocation, useOutletContext } from "react-router";

import { Results } from "@/ask/Results";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Warning } from "@/components/ui/notice";
import { useToast } from "@/components/ui/toast";
import { useSchema } from "@/connections/knowledge";
import type { ConnectionDetail } from "@/connections/queries";
import { AddToDashboard } from "@/dashboards/AddToDashboard";
import { Mascot } from "@/play/Mascot";
import { useDraft, useRunSql, useSaveQuery } from "@/sql/queries";
import { SqlEditor, type SqlEditorHandle } from "@/sql/SqlEditor";
import { SqlSide } from "@/sql/SqlSide";

/** Write and run SQL on the connection, read-only. The API checks every statement. */
export function SqlPage() {
  const connection = useOutletContext<ConnectionDetail>();
  if (connection.active_version === null) {
    return (
      <EmptyState title="The schema comes first.">
        Every query is checked against the tables, so they have to be read before you can run one.{" "}
        <Link to="../schema" relative="path" className="underline">
          Read it on the Schema tab.
        </Link>
      </EmptyState>
    );
  }
  return <Workbench key={connection.id} connection={connection} />;
}

function Workbench({ connection }: { connection: ConnectionDetail }) {
  const schema = useSchema(connection.id, true);
  const draft = useDraft(connection.id);
  const location = useLocation();
  // "Open in SQL editor" on an answer brings its SQL here.
  const [initial] = useState(() => sqlFrom(location.state) ?? draft.read());
  const [empty, setEmpty] = useState(initial.trim() === "");
  const editor = useRef<SqlEditorHandle>(null);
  const running = useRef<AbortController | null>(null);
  const [stopped, setStopped] = useState(false);
  const run = useRunSql(connection.id);
  const data = schema.data;
  const tables = useMemo(
    () =>
      Object.fromEntries(
        (data?.tables ?? []).map((table) => [table.ref, table.columns.map((column) => column.name)]),
      ),
    [data],
  );

  const start = () => {
    const sql = editor.current?.runnable().trim() ?? "";
    if (sql === "" || run.isPending) {
      return;
    }
    const controller = new AbortController();
    running.current = controller;
    setStopped(false);
    run.mutate({ sql, signal: controller.signal });
  };

  return (
    <div className="grid gap-4 lg:h-[calc(100vh-15rem)] lg:min-h-[34rem] lg:grid-cols-[17rem_minmax(0,1fr)]">
      <SqlSide
        connectionId={connection.id}
        tables={data?.tables ?? []}
        onInsert={(text) => editor.current?.insert(text)}
        onOpen={(sql) => editor.current?.replace(sql)}
      />
      <div className="flex min-h-0 flex-col gap-4">
        <div className="flex h-72 shrink-0 flex-col rounded-lg border border-border bg-card transition duration-150 focus-within:border-primary focus-within:ring-4 focus-within:ring-primary/15 lg:h-[42%]">
          <div className="min-h-0 flex-1">
            <SqlEditor
              ref={editor}
              initial={initial}
              dialect={connection.dialect}
              tables={tables}
              onRun={start}
              onChange={(text) => {
                draft.write(text);
                setEmpty(text.trim() === "");
              }}
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t border-border p-2">
            {run.isPending ? (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setStopped(true);
                  running.current?.abort();
                }}
              >
                <Square aria-hidden />
                Stop
              </Button>
            ) : (
              <Button size="sm" disabled={empty} onClick={start}>
                <Play aria-hidden />
                Run
              </Button>
            )}
            <span className="hidden text-xs text-muted-foreground sm:inline">
              Ctrl+Enter runs it, or only what you selected. Read-only.
            </span>
            <SaveForm connectionId={connection.id} disabled={empty} sql={() => editor.current?.text() ?? ""} />
          </div>
        </div>
        <section aria-label="Result" className="min-h-0 flex-1 overflow-y-auto">
          <Outcome connection={connection} run={run} stopped={stopped} />
        </section>
      </div>
    </div>
  );
}

function Outcome({
  connection,
  run,
  stopped,
}: {
  connection: ConnectionDetail;
  run: ReturnType<typeof useRunSql>;
  stopped: boolean;
}) {
  const [adding, setAdding] = useState(false);
  if (run.isPending) {
    return (
      <div role="status" className="flex items-center gap-3 p-4 text-sm">
        <Mascot mood="thinking" className="size-12" />
        Running the query…
      </div>
    );
  }
  if (stopped) {
    return (
      <p className="p-4 text-sm text-muted-foreground">
        Stopped waiting. The database may still be working on it, for 15 seconds at most.
      </p>
    );
  }
  if (run.isError) {
    return <ErrorNote error={run.error} />;
  }
  if (!run.data) {
    return (
      <EmptyState title="Your turn.">
        Write a query, or click a table on the left to put its name in. Rows show up here.
      </EmptyState>
    );
  }
  return (
    <div className="flex animate-enter flex-col gap-3">
      {run.data.warnings.map((warning) => (
        <Warning key={warning.check}>{warning.message}</Warning>
      ))}
      <Results title="Result" columns={run.data.columns} rows={run.data.rows} truncated={run.data.truncated} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">Took {run.data.elapsed_ms.toLocaleString()} ms</p>
        {/* Dashboards need SQL. */}
        {connection.dialect === "mongodb" ? null : (
          <>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                setAdding(true);
              }}
            >
              <LayoutDashboard aria-hidden />
              Add to dashboard
            </Button>
            <AddToDashboard
              connectionId={connection.id}
              title=""
              // What was run, not what the editor holds now.
              sql={run.variables.sql}
              columns={run.data.columns}
              rows={run.data.rows}
              open={adding}
              onOpenChange={setAdding}
            />
          </>
        )}
      </div>
    </div>
  );
}

function SaveForm({
  connectionId,
  disabled,
  sql,
}: {
  connectionId: string;
  disabled: boolean;
  sql: () => string;
}) {
  const [name, setName] = useState<string | null>(null);
  const save = useSaveQuery(connectionId);
  const notify = useToast();
  if (name === null) {
    return (
      <Button
        size="sm"
        variant="ghost"
        className="ml-auto"
        disabled={disabled}
        onClick={() => {
          setName("");
        }}
      >
        <Save aria-hidden />
        Save
      </Button>
    );
  }
  return (
    <form
      className="ml-auto flex flex-wrap items-center justify-end gap-2"
      onSubmit={(event: SyntheticEvent<HTMLFormElement>) => {
        event.preventDefault();
        save.mutate(
          { name: name.trim(), sql: sql() },
          {
            onSuccess: () => {
              notify("Saved");
              setName(null);
            },
          },
        );
      }}
    >
      {save.isError ? (
        <span role="alert" className="text-xs text-destructive">
          {save.error.message}
        </span>
      ) : null}
      <Input
        autoFocus
        aria-label="Name of the query"
        placeholder="Name it"
        className="h-8 w-44"
        value={name}
        maxLength={100}
        onChange={(event) => {
          setName(event.target.value);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            setName(null);
          }
        }}
      />
      <Button size="sm" type="submit" loading={save.isPending} disabled={name.trim() === ""}>
        Save query
      </Button>
    </form>
  );
}

function sqlFrom(state: unknown): string | null {
  if (typeof state === "object" && state !== null && "sql" in state) {
    return typeof state.sql === "string" ? state.sql : null;
  }
  return null;
}
