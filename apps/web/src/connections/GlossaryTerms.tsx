import { Pencil, Plus, Search, Trash2 } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { IconButton } from "@/components/ui/icon-button";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { type Term, type TermIn, useAddTerm, useEditTerm, useGlossary, useRemoveTerm } from "@/connections/knowledge";
import { SqlCode } from "@/sql/SqlCode";

/** Business terms the model is given when a question mentions them (LLD 9). */
export function GlossaryTerms({ connectionId, editable }: { connectionId: string; editable: boolean }) {
  const glossary = useGlossary(connectionId);
  const [search, setSearch] = useState("");
  const terms = glossary.data ?? [];
  const found = terms.filter((term) => matches(term, search));
  return (
    <section aria-labelledby="terms" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="terms" className="text-lg font-semibold">
            Terms{terms.length > 0 ? ` (${terms.length})` : ""}
          </h2>
          <p className="text-sm text-muted-foreground">What your words mean in this database. Every question that uses one gets its definition.</p>
        </div>
        {terms.length > 0 ? (
          <div className="relative w-full sm:w-64">
            <Search aria-hidden className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <Input
              type="search"
              aria-label="Search terms"
              placeholder="Search terms"
              className="pl-9"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
              }}
            />
          </div>
        ) : null}
      </div>
      {glossary.isError ? <ErrorNote error={glossary.error} /> : null}
      {glossary.data?.length === 0 ? (
        <EmptyState title="No terms yet.">
          A term tells the model what a word means here, like "active customer" or "revenue".
        </EmptyState>
      ) : null}
      {terms.length > 0 && found.length === 0 ? (
        <p className="text-sm text-muted-foreground">No term matches "{search}".</p>
      ) : null}
      <ul className="grid gap-3 md:grid-cols-2">
        {found.map((term) => (
          <TermCard key={term.term} term={term} connectionId={connectionId} editable={editable} />
        ))}
      </ul>
      {editable ? <NewTerm connectionId={connectionId} /> : null}
    </section>
  );
}

function matches(term: Term, search: string): boolean {
  const wanted = search.trim().toLowerCase();
  return [term.term, term.definition, ...term.synonyms].some((text) => text.toLowerCase().includes(wanted));
}

function TermCard({ term, connectionId, editable }: { term: Term; connectionId: string; editable: boolean }) {
  const [editing, setEditing] = useState(false);
  const edit = useEditTerm(connectionId);
  const remove = useRemoveTerm(connectionId);
  const notify = useToast();
  return (
    <li aria-label={term.term} className="group flex animate-enter flex-col gap-2 rounded-lg border border-border bg-card p-4 text-sm">
      {editing ? (
        <TermForm
          name={`Edit ${term.term}`}
          start={{
            term: term.term,
            synonyms: term.synonyms.join(", "),
            definition: term.definition,
            sqlHint: term.sql_hint ?? "",
          }}
          save="Save term"
          busy={edit.isPending}
          error={edit.error}
          onCancel={() => {
            setEditing(false);
          }}
          onSave={(body) => {
            edit.mutate(
              { name: term.term, body },
              {
                onSuccess: () => {
                  setEditing(false);
                  notify("Term saved");
                },
              },
            );
          }}
        />
      ) : (
        <>
          <div className="flex items-start gap-2">
            <h3 className="min-w-0 flex-1 text-base font-semibold break-words">{term.term}</h3>
            {editable ? (
              <span className="-mt-1.5 -mr-1.5 flex">
                <IconButton
                  label={`Edit ${term.term}`}
                  onClick={() => {
                    setEditing(true);
                  }}
                >
                  <Pencil />
                </IconButton>
                <IconButton
                  label={`Remove ${term.term}`}
                  disabled={remove.isPending}
                  onClick={() => {
                    remove.mutate(term.term, {
                      onSuccess: () => {
                        notify("Term removed");
                      },
                    });
                  }}
                >
                  <Trash2 />
                </IconButton>
              </span>
            ) : null}
          </div>
          <p>{term.definition}</p>
          {term.synonyms.length > 0 ? (
            <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              Also
              {term.synonyms.map((synonym) => (
                <Badge key={synonym}>{synonym}</Badge>
              ))}
            </p>
          ) : null}
          {term.sql_hint ? <SqlCode sql={term.sql_hint} className="mt-auto rounded-md bg-muted/60 p-2" /> : null}
          {remove.isError ? <ErrorNote error={remove.error} /> : null}
        </>
      )}
    </li>
  );
}

const EMPTY = { term: "", synonyms: "", definition: "", sqlHint: "" };

function NewTerm({ connectionId }: { connectionId: string }) {
  const [round, setRound] = useState(0);
  const add = useAddTerm(connectionId);
  const notify = useToast();
  return (
    <div className="rounded-lg border border-border bg-card p-4 text-sm">
      <TermForm
        key={round}
        name="New term"
        title="Add a term"
        start={EMPTY}
        save="Add term"
        busy={add.isPending}
        error={add.error}
        onSave={(body) => {
          add.mutate(body, {
            onSuccess: () => {
              setRound(round + 1);
              notify("Term added");
            },
          });
        }}
      />
    </div>
  );
}

function TermForm({
  name,
  title,
  start,
  save,
  busy,
  error,
  onSave,
  onCancel,
}: {
  name: string;
  title?: string;
  start: typeof EMPTY;
  save: string;
  busy: boolean;
  error: Error | null;
  onSave: (term: TermIn) => void;
  onCancel?: () => void;
}) {
  const [form, setForm] = useState(start);
  const set = (field: keyof typeof EMPTY) => (event: { target: { value: string } }) => {
    setForm({ ...form, [field]: event.target.value });
  };
  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    onSave({
      term: form.term.trim(),
      synonyms: form.synonyms
        .split(",")
        .map((synonym) => synonym.trim())
        .filter((synonym) => synonym.length > 0),
      definition: form.definition.trim(),
      sql_hint: form.sqlHint.trim() || null,
    });
  };
  return (
    <form onSubmit={submit} aria-label={name} className="flex flex-col gap-3">
      {title ? <h3 className="font-medium">{title}</h3> : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          Term
          <Input required maxLength={200} placeholder="family friendly" value={form.term} onChange={set("term")} />
        </label>
        <label className="flex flex-col gap-1">
          Synonyms, separated by commas
          <Input placeholder="for kids" value={form.synonyms} onChange={set("synonyms")} />
        </label>
      </div>
      <label className="flex flex-col gap-1">
        Definition
        <Input required maxLength={2_000} placeholder="Films rated G or PG." value={form.definition} onChange={set("definition")} />
      </label>
      <label className="flex flex-col gap-1">
        SQL hint
        <Input
          maxLength={2_000}
          placeholder="film.rating in ('G', 'PG')"
          className="font-mono text-xs"
          value={form.sqlHint}
          onChange={set("sqlHint")}
        />
      </label>
      <p className="text-xs text-muted-foreground">
        Name columns with their table: analysts get the term only when they may see every table
        the hint names.
      </p>
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={busy}>
          {onCancel ? null : <Plus aria-hidden />}
          {save}
        </Button>
        {onCancel ? (
          <Button size="sm" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        ) : null}
      </div>
      {error ? <ErrorNote error={error} /> : null}
    </form>
  );
}
