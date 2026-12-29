import { ApiError, type ErrorBody } from "@/api/client";

/** The events of POST /v1/connections/{id}/ask (LLD 15). The last one ends the stream. */
export type AskEvent =
  | { name: "started"; data: { trace_id: string; conversation_id: string } }
  | { name: "rewritten"; data: { standalone: string | null } }
  | { name: "retrieved"; data: { tables: string[] } }
  | { name: "sql"; data: { sql: string; explanation: string } }
  | { name: "rows"; data: { columns: string[]; rows: unknown[][]; truncated: boolean } }
  | { name: "warnings"; data: ResultWarning[] }
  | { name: "done"; data: { assumptions: string[]; glossary_terms: string[] } }
  | { name: "schema_answer"; data: SchemaAnswer }
  | { name: "clarification"; data: Clarification }
  | { name: "refusal"; data: { question: string; reason: string; trace_id: string } }
  | { name: "write_proposal"; data: WriteProposal }
  | { name: "error"; data: { code: string; message: string; hint: string | null } };

export interface ResultWarning {
  check: string;
  message: string;
  blocking: boolean;
  options: string[];
}

/** An answer about the tables themselves. No query ran, so it has no rows. */
export interface SchemaAnswer {
  text: string;
  tables: string[];
  follow_ups: string[];
}

export interface Clarification {
  question: string;
  clarifying_question: string;
  options: string[];
  reason: string;
  sql: string | null;
  trace_id: string;
}

export interface WriteProposal {
  write_request_id: string;
  sql: string;
  sql_hash: string;
  explanation: string;
  affected_rows: number;
  sample_rows: Record<string, unknown>[];
  cascades: string[];
  triggers: string[];
  expires_at: string;
  trace_id: string;
}

export interface AskBody {
  question: string;
  conversation_id?: string;
  timezone: string;
}

/** Split SSE text into events. Returns the events and the unfinished rest of the text.
 * Comment lines (keep-alives) are skipped. */
export function parseEvents(text: string): { events: AskEvent[]; rest: string } {
  const blocks = text.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: AskEvent[] = [];
  for (const block of blocks) {
    let name = "";
    let data = "";
    for (const line of block.split("\n")) {
      if (line.startsWith("event: ")) {
        name = line.slice("event: ".length);
      } else if (line.startsWith("data: ")) {
        data += line.slice("data: ".length);
      }
    }
    if (name !== "" && data !== "") {
      events.push({ name, data: JSON.parse(data) as unknown } as AskEvent);
    }
  }
  return { events, rest };
}

/** Ask a question and hand each event to `onEvent` as it arrives. A failure before the question
 * runs (unknown connection, budget, no schema) throws an ApiError instead. */
export async function streamAnswer(
  connectionId: string,
  body: AskBody,
  onEvent: (event: AskEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(
    `${window.location.origin}/api/v1/connections/${encodeURIComponent(connectionId)}/ask`,
    {
      method: "POST",
      headers: {
        "content-type": "application/json",
        accept: "text/event-stream",
        "x-requested-with": "dbsay",
      },
      body: JSON.stringify(body),
      signal,
    },
  );
  if (!response.ok || response.body === null) {
    throw new ApiError(response.status, await errorOf(response));
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) {
      break;
    }
    const parsed = parseEvents(buffer + value);
    buffer = parsed.rest;
    parsed.events.forEach(onEvent);
  }
  parseEvents(`${buffer}\n\n`).events.forEach(onEvent);
}

async function errorOf(response: Response): Promise<ErrorBody> {
  try {
    const body = (await response.json()) as { error?: ErrorBody };
    if (body.error) {
      return body.error;
    }
  } catch {
    // Not JSON: say what the status was.
  }
  return {
    code: "unexpected_response",
    message: `the API answered ${response.status.toString()}`,
    details: {},
    trace_id: null,
  };
}
