import { type SyntheticEvent, useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  useAddVerifiedQuery,
  useRemoveVerifiedQuery,
  useVerifiedQueries,
} from "@/connections/knowledge";

/** Questions with SQL an admin vouches for; the model sees the closest ones as examples. */
export function VerifiedQueries({ connectionId }: { connectionId: string }) {
  const queries = useVerifiedQueries(connectionId, true);
  const remove = useRemoveVerifiedQuery(connectionId);
  return (
    <section aria-labelledby="verified" className="flex flex-col gap-3">
      <h2 id="verified" className="font-medium">
        Verified queries
      </h2>
      {queries.isError ? <ErrorNote error={queries.error} /> : null}
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      {queries.data?.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          None yet. Add one here, or mark an answer right on the Ask tab and save it.
        </p>
      ) : null}
      <ul className="flex flex-col gap-2">
        {queries.data?.map((query) => (
          <li key={query.id} aria-label={query.question} className="rounded-md border border-border bg-card p-3 text-sm">
            <div className="flex items-start gap-2">
              <div className="min-w-0">
                <p>{query.question}</p>
                <pre className="mt-1 overflow-x-auto text-xs text-muted-foreground">{query.sql}</pre>
                <p className="mt-1 text-xs text-muted-foreground">
                  {query.source === "user_feedback" ? "From an answer marked right" : "Written by an admin"}
                </p>
              </div>
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto"
                aria-label={`Remove ${query.question}`}
                disabled={remove.isPending}
                onClick={() => {
                  remove.mutate(query.id);
                }}
              >
                Remove
              </Button>
            </div>
          </li>
        ))}
      </ul>
      <NewVerifiedQuery connectionId={connectionId} />
    </section>
  );
}

function NewVerifiedQuery({ connectionId }: { connectionId: string }) {
  const [question, setQuestion] = useState("");
  const [sql, setSql] = useState("");
  const add = useAddVerifiedQuery(connectionId);
  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    add.mutate(
      { question: question.trim(), sql: sql.trim() },
      {
        onSuccess: () => {
          setQuestion("");
          setSql("");
        },
      },
    );
  };
  return (
    <form onSubmit={submit} aria-label="New verified query" className="flex flex-col gap-2 rounded-md border border-border bg-card p-3 text-sm">
      <p className="font-medium">Add a verified query</p>
      <label className="flex flex-col gap-1">
        Question
        <Input
          required
          maxLength={2_000}
          value={question}
          onChange={(event) => {
            setQuestion(event.target.value);
          }}
        />
      </label>
      <label className="flex flex-col gap-1">
        SQL
        <textarea
          required
          maxLength={20_000}
          className="min-h-20 rounded-md border border-border bg-background p-2 font-mono text-xs"
          value={sql}
          onChange={(event) => {
            setSql(event.target.value);
          }}
        />
      </label>
      <p className="text-xs text-muted-foreground">
        It must be a read the guard accepts. It is saved without running, so try it on the Ask
        tab first.
      </p>
      <div>
        <Button type="submit" size="sm" disabled={add.isPending}>
          Add query
        </Button>
      </div>
      {add.isError ? <ErrorNote error={add.error} /> : null}
    </form>
  );
}
