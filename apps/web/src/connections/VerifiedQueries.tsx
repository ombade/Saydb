import { BadgeCheck, Trash2 } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { EmptyState } from "@/components/ui/empty-state";
import { IconButton } from "@/components/ui/icon-button";
import { Input } from "@/components/ui/input";
import {
  useAddVerifiedQuery,
  useRemoveVerifiedQuery,
  useVerifiedQueries,
} from "@/connections/knowledge";
import { SqlCode } from "@/sql/SqlCode";

/** Questions with SQL an admin vouches for; the model sees the closest ones as examples. */
export function VerifiedQueries({ connectionId, dialect }: { connectionId: string; dialect: string }) {
  const queries = useVerifiedQueries(connectionId, true);
  const remove = useRemoveVerifiedQuery(connectionId);
  return (
    <section aria-labelledby="verified" className="flex flex-col gap-4">
      <div>
        <h2 id="verified" className="text-lg font-semibold">
          Verified queries
        </h2>
        <p className="text-sm text-muted-foreground">Questions with an answer you vouch for. New questions like them follow their example.</p>
      </div>
      {queries.isError ? <ErrorNote error={queries.error} /> : null}
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      {queries.data?.length === 0 ? (
        <EmptyState title="None yet.">Add one here, or mark an answer right on the Ask tab and save it.</EmptyState>
      ) : null}
      <ul className="flex flex-col gap-3">
        {queries.data?.map((query) => (
          <li key={query.id} aria-label={query.question} className="animate-enter overflow-hidden rounded-lg border border-border bg-card text-sm">
            <div className="flex items-start gap-3 p-4">
              <BadgeCheck aria-hidden className="mt-0.5 size-4 shrink-0 text-success" />
              <p className="min-w-0 flex-1 font-medium">{query.question}</p>
              <Badge>{query.source === "user_feedback" ? "From an answer marked right" : "Written by an admin"}</Badge>
              <CopyButton text={query.sql} label={`Copy the query of ${query.question}`} />
              <IconButton
                label={`Remove ${query.question}`}
                disabled={remove.isPending}
                onClick={() => {
                  remove.mutate(query.id);
                }}
              >
                <Trash2 />
              </IconButton>
            </div>
            <SqlCode sql={query.sql} dialect={dialect} className="border-t border-border bg-muted/50 p-4" />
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
    <form onSubmit={submit} aria-label="New verified query" className="flex flex-col gap-3 rounded-lg border border-border bg-card p-4 text-sm">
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
