import type { AskEvent, Clarification, ResultWarning, WriteProposal } from "@/ask/stream";

/** One question and everything the stream said about it. */
export interface Turn {
  id: number;
  question: string;
  status: "asking" | "answered" | "ended" | "stopped";
  /** From a thread opened again, so it has no rows. */
  earlier: boolean;
  /** An earlier turn that proposed a change; the change itself is on Approvals. */
  proposedEarlier: boolean;
  traceId: string | null;
  standalone: string | null;
  tables: string[];
  sql: string | null;
  explanation: string;
  result: { columns: string[]; rows: unknown[][]; truncated: boolean } | null;
  warnings: ResultWarning[];
  assumptions: string[];
  glossaryTerms: string[];
  clarification: Clarification | null;
  refusal: string | null;
  proposal: WriteProposal | null;
  error: { code: string; message: string; hint: string | null; traceId: string | null } | null;
}

export function newTurn(id: number, question: string): Turn {
  return {
    id,
    question,
    status: "asking",
    earlier: false,
    proposedEarlier: false,
    traceId: null,
    standalone: null,
    tables: [],
    sql: null,
    explanation: "",
    result: null,
    warnings: [],
    assumptions: [],
    glossaryTerms: [],
    clarification: null,
    refusal: null,
    proposal: null,
    error: null,
  };
}

/** The turn after one more event. */
export function applyEvent(turn: Turn, event: AskEvent): Turn {
  switch (event.name) {
    case "started":
      return { ...turn, traceId: event.data.trace_id };
    case "rewritten":
      return { ...turn, standalone: event.data.standalone };
    case "retrieved":
      return { ...turn, tables: event.data.tables };
    case "sql":
      return { ...turn, sql: event.data.sql, explanation: event.data.explanation };
    case "rows":
      return { ...turn, result: event.data };
    case "warnings":
      return { ...turn, warnings: event.data };
    case "done":
      return {
        ...turn,
        status: "answered",
        assumptions: event.data.assumptions,
        glossaryTerms: event.data.glossary_terms,
      };
    case "clarification":
      return { ...turn, status: "ended", clarification: event.data };
    case "refusal":
      return { ...turn, status: "ended", refusal: event.data.reason };
    case "write_proposal":
      return { ...turn, status: "ended", proposal: event.data };
    case "error":
      return {
        ...turn,
        status: "ended",
        error: { ...event.data, traceId: turn.traceId },
      };
  }
}
