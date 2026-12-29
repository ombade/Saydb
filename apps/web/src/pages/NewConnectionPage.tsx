import { type ReactNode, type SyntheticEvent, useState } from "react";
import { useNavigate } from "react-router";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PrivilegeReport } from "@/connections/PrivilegeReport";
import {
  type NewConnection,
  useCheckConnection,
  useCreateConnection,
} from "@/connections/queries";

const DIALECTS: Record<string, string> = {
  postgresql: "PostgreSQL",
  postgres: "PostgreSQL",
  mysql: "MySQL",
  mongodb: "MongoDB",
};

/** The database kind the connection string names, or null while it names none we know. */
export function dialectOf(dsn: string): string | null {
  const scheme = /^([a-z]+)(\+[a-z]+)?:\/\//.exec(dsn.trim())?.[1];
  return scheme ? (DIALECTS[scheme] ?? null) : null;
}

export function NewConnectionPage() {
  const [name, setName] = useState("");
  const [readDsn, setReadDsn] = useState("");
  const [writeDsn, setWriteDsn] = useState("");
  const [policy, setPolicy] = useState<NewConnection["write_policy"]>("second_person");
  const check = useCheckConnection();
  const create = useCreateConnection();
  const navigate = useNavigate();

  const body: NewConnection = {
    name: name.trim(),
    read_dsn: readDsn.trim(),
    write_dsn: writeDsn.trim() === "" ? null : writeDsn.trim(),
    write_policy: policy,
  };
  const dialect = dialectOf(readDsn);
  const ready = body.name !== "" && dialect !== null;

  const save = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    create.mutate(body, {
      onSuccess: (created) => {
        void navigate(`/c/${created.id}/schema`);
      },
    });
  };

  return (
    <section className="max-w-2xl">
      <h1 className="text-xl font-semibold">Connect a database</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Connection strings are encrypted before they are stored and are never shown again.
      </p>
      <form onSubmit={save} className="mt-6 flex flex-col gap-4">
        <Field label="Name" htmlFor="name">
          <Input
            id="name"
            value={name}
            maxLength={100}
            placeholder="Pagila"
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        </Field>
        <Field
          label="Read connection string"
          htmlFor="read-dsn"
          note={
            dialect
              ? `${dialect}. Questions use this one; it should only be able to read.`
              : "postgresql://user:password@host:5432/database, mysql://… or mongodb+srv://…"
          }
        >
          <Input
            id="read-dsn"
            type="password"
            autoComplete="off"
            value={readDsn}
            onChange={(event) => {
              setReadDsn(event.target.value);
              check.reset();
            }}
          />
        </Field>
        <Field
          label="Write connection string (optional)"
          htmlFor="write-dsn"
          note="Only for approved changes. Leave it empty and nothing can be written."
        >
          <Input
            id="write-dsn"
            type="password"
            autoComplete="off"
            value={writeDsn}
            onChange={(event) => {
              setWriteDsn(event.target.value);
            }}
          />
        </Field>
        {writeDsn.trim() !== "" ? (
          <Field label="Who approves a change" htmlFor="policy">
            <select
              id="policy"
              value={policy}
              onChange={(event) => {
                setPolicy(event.target.value as NewConnection["write_policy"]);
              }}
              className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
            >
              <option value="second_person">Someone other than the person who asked</option>
              <option value="self_confirmation">The person who asked, or an admin</option>
            </select>
          </Field>
        ) : null}
        <div className="flex gap-2">
          <Button
            type="button"
            variant="secondary"
            disabled={!ready || check.isPending}
            onClick={() => {
              check.mutate(body);
            }}
          >
            {check.isPending ? "Testing…" : "Test connection"}
          </Button>
          <Button type="submit" disabled={!ready || create.isPending || check.data?.refused}>
            {create.isPending ? "Saving…" : "Save"}
          </Button>
        </div>
      </form>
      <div className="mt-6 flex flex-col gap-3">
        {check.error ? <ErrorNote error={check.error} /> : null}
        {create.error ? <ErrorNote error={create.error} /> : null}
        {check.data ? (
          <>
            <p className="text-sm">
              Reached {check.data.database ?? "the database"} ({check.data.server_version}).
            </p>
            <PrivilegeReport privileges={check.data.privileges} />
            {check.data.refused ? (
              <p className="text-sm text-destructive">
                This workspace refuses such a credential. Make a select-only role first.
              </p>
            ) : null}
          </>
        ) : null}
      </div>
    </section>
  );
}

function Field({
  label,
  htmlFor,
  note,
  children,
}: {
  label: string;
  htmlFor: string;
  note?: string;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={htmlFor} className="text-sm font-medium">
        {label}
      </label>
      {children}
      {note ? <p className="text-xs text-muted-foreground">{note}</p> : null}
    </div>
  );
}
