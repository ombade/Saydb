import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useOutletContext, useSearchParams } from "react-router";

import { ApiError } from "@/api/client";
import { useInfo } from "@/api/info";
import { QuestionBox } from "@/ask/QuestionBox";
import { type AskEvent, streamAnswer } from "@/ask/stream";
import { OVERVIEW_QUESTION, suggestQuestions } from "@/ask/suggestions";
import { ThreadList } from "@/ask/ThreadList";
import { fromSaved, useThread } from "@/ask/threads";
import { applyEvent, newTurn, type Turn } from "@/ask/turns";
import { TurnView } from "@/ask/TurnView";
import { ErrorNote } from "@/components/ErrorNote";
import { Skeleton } from "@/components/ui/skeleton";
import { IngestionPanel } from "@/connections/IngestionPanel";
import { useSchema } from "@/connections/knowledge";
import { type ConnectionDetail, isActive } from "@/connections/queries";
import { cn } from "@/lib/utils";
import { Mascot } from "@/play/Mascot";

const TIMEZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;

/** The thread list and one conversation. The open thread is in the address (`?thread=`), so a
 * reload or a bookmark opens it again. */
export function AskPage() {
  const connection = useOutletContext<ConnectionDetail>();
  const [params, setParams] = useSearchParams();
  const threadId = params.get("thread");
  const [fresh, setFresh] = useState(0);
  // A new conversation gets its id with its first question. It has to stay mounted then, or the
  // answer being streamed would be lost, so it keeps the key it started with.
  const [live, setLive] = useState<{ id: string; key: string } | null>(null);
  const key = live !== null && live.id === threadId ? live.key : (threadId ?? `new-${fresh}`);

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

  return (
    <div className="grid gap-6 lg:grid-cols-[15rem_minmax(0,1fr)]">
      <div className="order-last lg:order-first">
        <ThreadList
          connectionId={connection.id}
          currentId={threadId}
          onNew={() => {
            setLive(null);
            setFresh(fresh + 1);
            setParams({});
          }}
        />
      </div>
      <Conversation
        key={`${connection.id}/${key}`}
        connection={connection}
        threadId={threadId}
        onStarted={(id) => {
          if (id !== threadId) {
            setLive({ id, key });
            setParams({ thread: id }, { replace: true });
          }
        }}
      />
    </div>
  );
}

/** Questions and answers. Follow-ups keep the conversation, so "and per store?" builds on the
 * question before it. `threadId` is read once, when it opens. */
function Conversation({
  connection,
  threadId,
  onStarted,
}: {
  connection: ConnectionDetail;
  threadId: string | null;
  onStarted: (id: string) => void;
}) {
  const queryClient = useQueryClient();
  const [opened] = useState(threadId);
  const saved = useThread(opened);
  const earlier = (saved.data?.turns ?? []).map(fromSaved);
  const [turns, setTurns] = useState<Turn[]>([]);
  const conversation = useRef<string | null>(opened);
  const running = useRef<AbortController | null>(null);
  const asking = turns.at(-1)?.status === "asking";
  const info = useInfo();
  // The API's suggestions are written for the sample; other databases get some from their schema.
  const schema = useSchema(connection.id, true);
  const suggested =
    connection.name === info.sample_name
      ? info.try_these
      : suggestQuestions(schema.data?.tables ?? []);
  const location = useLocation();
  const navigate = useNavigate();
  // A new count gives the box this text to start with.
  const [draft, setDraft] = useState({ text: "", count: 0 });
  const edit = (text: string) => {
    setDraft({ text, count: draft.count + 1 });
  };
  const taken = useRef<string | null>(null);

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
        onStarted(event.data.conversation_id);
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
        void queryClient.invalidateQueries({ queryKey: ["threads", connection.id] });
        // The question may have proposed a change, which the sidebar counts.
        void queryClient.invalidateQueries({ queryKey: ["writes"] });
      });
  };

  useEffect(() => {
    // A question from the home page or the command menu is asked here, once: a reload must not
    // ask it again. One that comes while another is running waits for it.
    const question = questionFrom(location.state);
    if (question !== null && !asking && taken.current !== location.key) {
      taken.current = location.key;
      void navigate({ search: location.search }, { replace: true, state: null });
      ask(question);
    }
  });

  if (saved.isError) {
    return <ErrorNote error={saved.error} />;
  }

  const fresh = opened === null && turns.length === 0;
  return (
    <div className="mx-auto flex min-h-[calc(100vh-16rem)] w-full max-w-5xl min-w-0 flex-col gap-8">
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
          {opened !== null && saved.isPending ? <Skeleton lines={5} /> : null}
          {saved.data?.truncated ? (
            <p className="text-sm text-muted-foreground">Only the latest questions are shown.</p>
          ) : null}
          {earlier.map((turn) => (
            <TurnView key={`earlier-${turn.id}`} turn={turn} connectionId={connection.id} onAnswer={ask} onEdit={edit} />
          ))}
          {turns.map((turn) => (
            <TurnView key={turn.id} turn={turn} connectionId={connection.id} onAnswer={ask} onEdit={edit} />
          ))}
        </div>
      )}
      {/* With nothing above to scroll through, it would only cover the greeting on a phone. */}
      <div className={cn("-mx-2 flex flex-col gap-4 bg-background px-2 pb-4", !fresh && "sticky bottom-0")}>
        {fresh && suggested.length > 0 ? <TryThese questions={[OVERVIEW_QUESTION, ...suggested]} onPick={ask} /> : null}
        <QuestionBox
          key={draft.count}
          initial={draft.text}
          placeholder={fresh ? `Ask ${connection.name} a question` : "Ask a follow-up"}
          onAsk={ask}
          onStop={
            asking
              ? () => {
                  running.current?.abort();
                }
              : undefined
          }
        />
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
