import { Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useOutletContext } from "react-router";

import { ApiError } from "@/api/client";
import { useInfo } from "@/api/info";
import { QuestionBox } from "@/ask/QuestionBox";
import { type AskEvent, streamAnswer } from "@/ask/stream";
import { suggestQuestions } from "@/ask/suggestions";
import { applyEvent, newTurn, type Turn } from "@/ask/turns";
import { TurnView } from "@/ask/TurnView";
import { Button } from "@/components/ui/button";
import { IngestionPanel } from "@/connections/IngestionPanel";
import { useSchema } from "@/connections/knowledge";
import { type ConnectionDetail, isActive } from "@/connections/queries";
import { Mascot } from "@/play/Mascot";

const TIMEZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;

/** Questions and answers on one connection. Follow-ups keep the conversation, so "and per
 * store?" builds on the question before it. */
export function AskPage() {
  const connection = useOutletContext<ConnectionDetail>();
  const [turns, setTurns] = useState<Turn[]>([]);
  const conversation = useRef<string | null>(null);
  const running = useRef<AbortController | null>(null);
  const asking = turns.at(-1)?.status === "asking";
  const info = useInfo();
  // The API's suggestions are written for the sample; other databases get some from their schema.
  const schema = useSchema(connection.id, connection.active_version !== null);
  const suggested =
    connection.name === info.sample_name
      ? info.try_these
      : suggestQuestions(schema.data?.tables ?? []);
  const location = useLocation();
  const navigate = useNavigate();
  const carried = useRef(questionFrom(location.state));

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

  useEffect(() => {
    // A question typed on the home page is asked here, once: a reload must not ask it again.
    const question = carried.current;
    if (question !== null && connection.active_version !== null) {
      carried.current = null;
      void navigate(".", { replace: true, state: null });
      ask(question);
    }
  });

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

  const fresh = turns.length === 0;
  return (
    <div className="mx-auto flex min-h-[calc(100vh-16rem)] max-w-5xl flex-col gap-8">
      {fresh ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 pt-6 text-center">
          <Mascot className="size-28" />
          <h2 className="text-2xl font-semibold tracking-tight">What would you like to know?</h2>
          <p className="max-w-md text-sm text-muted-foreground">
            Ask {connection.name} in your own words. You'll see the SQL and the rows behind every answer.
          </p>
        </div>
      ) : (
        <div className="flex flex-1 flex-col gap-10">
          {turns.map((turn) => (
            <TurnView key={turn.id} turn={turn} connectionId={connection.id} onAnswer={ask} />
          ))}
        </div>
      )}
      <div className="sticky bottom-0 -mx-2 flex flex-col gap-4 bg-background px-2 pb-4">
        {fresh && suggested.length > 0 ? <TryThese questions={suggested} onPick={ask} /> : null}
        <QuestionBox
          placeholder={fresh ? `Ask ${connection.name} a question` : "Ask a follow-up"}
          onAsk={ask}
          onStop={
            asking
              ? () => {
                  running.current?.abort();
                }
              : undefined
          }
        >
          {!fresh && !asking ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                conversation.current = null;
                setTurns([]);
              }}
            >
              <Plus aria-hidden />
              New conversation
            </Button>
          ) : null}
        </QuestionBox>
      </div>
    </div>
  );
}

function questionFrom(state: unknown): string | null {
  if (typeof state === "object" && state !== null && "question" in state) {
    return typeof state.question === "string" ? state.question : null;
  }
  return null;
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
    <section aria-labelledby="try-these">
      <h2 id="try-these" className="sr-only">
        Try these
      </h2>
      <ul className="cascade flex flex-wrap justify-center gap-2">
        {questions.map((question) => (
          <li key={question}>
            <button
              type="button"
              onClick={() => {
                onPick(question);
              }}
              className="rounded-full border border-border bg-card px-4 py-2 text-sm transition duration-150 outline-none hover:-translate-y-0.5 hover:border-primary hover:bg-primary/10 focus-visible:ring-2 focus-visible:ring-ring active:translate-y-0"
            >
              {question}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
