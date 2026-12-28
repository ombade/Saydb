import { type SyntheticEvent, useRef, useState } from "react";
import { Link, useOutletContext } from "react-router";

import { ApiError } from "@/api/client";
import { useInfo } from "@/api/info";
import { type AskEvent, streamAnswer } from "@/ask/stream";
import { applyEvent, newTurn, type Turn } from "@/ask/turns";
import { TurnView } from "@/ask/TurnView";
import { Button } from "@/components/ui/button";
import { IngestionPanel } from "@/connections/IngestionPanel";
import { type ConnectionDetail, isActive } from "@/connections/queries";

const TIMEZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;

/** Questions and answers on one connection. Follow-ups keep the conversation, so "and per
 * store?" builds on the question before it. */
export function AskPage() {
  const connection = useOutletContext<ConnectionDetail>();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const conversation = useRef<string | null>(null);
  const running = useRef<AbortController | null>(null);
  const asking = turns.at(-1)?.status === "asking";
  const info = useInfo();
  // Suggestions are written for the sample, so only its connection shows them.
  const suggested = connection.name === info.sample_name ? info.try_these : [];

  const update = (id: number, change: (turn: Turn) => Turn) => {
    setTurns((all) => all.map((turn) => (turn.id === id ? change(turn) : turn)));
  };

  const ask = (text: string) => {
    const trimmed = text.trim();
    if (trimmed === "" || asking) {
      return;
    }
    const id = turns.length + 1;
    const controller = new AbortController();
    running.current = controller;
    setTurns((all) => [...all, newTurn(id, trimmed)]);
    setQuestion("");
    const onEvent = (event: AskEvent) => {
      if (event.name === "started") {
        conversation.current = event.data.conversation_id;
      }
      update(id, (turn) => applyEvent(turn, event));
    };
    const body = {
      question: trimmed,
      timezone: TIMEZONE,
      ...(conversation.current ? { conversation_id: conversation.current } : {}),
    };
    streamAnswer(connection.id, body, onEvent, controller.signal)
      .catch((error: unknown) => {
        update(id, (turn) => failed(turn, error, controller.signal.aborted));
      })
      .finally(() => {
        update(id, (turn) => (turn.status === "asking" ? { ...turn, status: "ended" } : turn));
      });
  };

  if (connection.active_version === null && isActive(connection.latest_job)) {
    return <IngestionPanel connection={connection} />;
  }

  if (connection.active_version === null) {
    return (
      <p className="text-sm">
        Questions need the schema first.{" "}
        <Link to="schema" className="underline">
          Read it on the Schema tab.
        </Link>
      </p>
    );
  }

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    ask(question);
  };

  return (
    <div className="flex flex-col gap-8">
      {turns.map((turn) => (
        <TurnView key={turn.id} turn={turn} connectionId={connection.id} onAnswer={ask} />
      ))}
      {turns.length === 0 && suggested.length > 0 ? (
        <TryThese questions={suggested} onPick={ask} />
      ) : null}
      <form onSubmit={submit} className="flex gap-2">
        <label htmlFor="question" className="sr-only">
          Question
        </label>
        <input
          id="question"
          value={question}
          maxLength={2000}
          placeholder={`Ask ${connection.name} a question`}
          onChange={(event) => {
            setQuestion(event.target.value);
          }}
          className="h-10 flex-1 rounded-md border border-input bg-background px-3 text-sm"
        />
        {asking ? (
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              running.current?.abort();
            }}
          >
            Stop
          </Button>
        ) : (
          <Button type="submit" disabled={question.trim() === ""}>
            Ask
          </Button>
        )}
        {turns.length > 0 && !asking ? (
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              conversation.current = null;
              setTurns([]);
            }}
          >
            New conversation
          </Button>
        ) : null}
      </form>
    </div>
  );
}

function failed(turn: Turn, error: unknown, stopped: boolean): Turn {
  if (stopped) {
    return { ...turn, status: "stopped" };
  }
  const apiError = error instanceof ApiError ? error : null;
  return {
    ...turn,
    status: "ended",
    error: {
      code: apiError?.code ?? "network_error",
      message: error instanceof Error ? error.message : "the request failed",
      hint: apiError?.hint ?? null,
      traceId: apiError?.traceId ?? turn.traceId,
    },
  };
}

function TryThese({ questions, onPick }: { questions: string[]; onPick: (question: string) => void }) {
  return (
    <section aria-labelledby="try-these" className="flex flex-col gap-2">
      <h2 id="try-these" className="text-sm font-medium">
        Try these
      </h2>
      <ul className="flex flex-wrap gap-2">
        {questions.map((question) => (
          <li key={question}>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => {
                onPick(question);
              }}
            >
              {question}
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
