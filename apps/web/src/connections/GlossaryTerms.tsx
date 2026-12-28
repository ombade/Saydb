import { type SyntheticEvent, useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useAddTerm, useGlossary, useRemoveTerm } from "@/connections/knowledge";

/** Business terms the model is given when a question mentions them (LLD 9). */
export function GlossaryTerms({ connectionId, editable }: { connectionId: string; editable: boolean }) {
  const glossary = useGlossary(connectionId);
  const remove = useRemoveTerm(connectionId);
  return (
    <section aria-labelledby="terms" className="flex flex-col gap-3">
      <h2 id="terms" className="font-medium">
        Terms
      </h2>
      {glossary.isError ? <ErrorNote error={glossary.error} /> : null}
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      {glossary.data?.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No terms yet. A term tells the model what a word means here, like "active customer".
        </p>
      ) : null}
      <ul className="flex flex-col gap-2">
        {glossary.data?.map((term) => (
          <li key={term.term} aria-label={term.term} className="rounded-md border border-border bg-card p-3 text-sm">
            <div className="flex items-start gap-2">
              <div>
                <p className="font-medium">{term.term}</p>
                {term.synonyms.length > 0 ? (
                  <p className="text-xs text-muted-foreground">Also: {term.synonyms.join(", ")}</p>
                ) : null}
                <p className="mt-1">{term.definition}</p>
                {term.sql_hint ? (
                  <code className="mt-1 block text-xs text-muted-foreground">{term.sql_hint}</code>
                ) : null}
              </div>
              {editable ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="ml-auto"
                  aria-label={`Remove ${term.term}`}
                  disabled={remove.isPending}
                  onClick={() => {
                    remove.mutate(term.term);
                  }}
                >
                  Remove
                </Button>
              ) : null}
            </div>
          </li>
        ))}
      </ul>
      {editable ? <NewTerm connectionId={connectionId} /> : null}
    </section>
  );
}

const EMPTY = { term: "", synonyms: "", definition: "", sqlHint: "" };

function NewTerm({ connectionId }: { connectionId: string }) {
  const [form, setForm] = useState(EMPTY);
  const add = useAddTerm(connectionId);
  const set = (field: keyof typeof EMPTY) => (event: { target: { value: string } }) => {
    setForm({ ...form, [field]: event.target.value });
  };
  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    add.mutate(
      {
        term: form.term.trim(),
        synonyms: form.synonyms
          .split(",")
          .map((synonym) => synonym.trim())
          .filter((synonym) => synonym.length > 0),
        definition: form.definition.trim(),
        sql_hint: form.sqlHint.trim() || null,
      },
      {
        onSuccess: () => {
          setForm(EMPTY);
        },
      },
    );
  };
  return (
    <form onSubmit={submit} aria-label="New term" className="flex flex-col gap-2 rounded-md border border-border bg-card p-3 text-sm">
      <p className="font-medium">Add a term</p>
      <label className="flex flex-col gap-1">
        Term
        <Input required maxLength={200} value={form.term} onChange={set("term")} />
      </label>
      <label className="flex flex-col gap-1">
        Synonyms, separated by commas
        <Input value={form.synonyms} onChange={set("synonyms")} />
      </label>
      <label className="flex flex-col gap-1">
        Definition
        <Input required maxLength={2_000} value={form.definition} onChange={set("definition")} />
      </label>
      <label className="flex flex-col gap-1">
        SQL hint
        <Input
          maxLength={2_000}
          placeholder="film.rating in ('G', 'PG')"
          value={form.sqlHint}
          onChange={set("sqlHint")}
        />
      </label>
      <p className="text-xs text-muted-foreground">
        Name columns with their table: analysts get the term only when they may see every table
        the hint names.
      </p>
      <div>
        <Button type="submit" size="sm" disabled={add.isPending}>
          Add term
        </Button>
      </div>
      {add.isError ? <ErrorNote error={add.error} /> : null}
    </form>
  );
}
