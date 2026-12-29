import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { newTurn, type Turn } from "@/ask/turns";

export type Thread = components["schemas"]["ThreadOut"];
type SavedTurn = components["schemas"]["TurnOut"];

/** The person's own threads on a connection, latest activity first. Off without a connection. */
export function useThreads(connectionId: string, search: string) {
  return useInfiniteQuery({
    queryKey: ["threads", connectionId, search],
    enabled: connectionId !== "",
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/v1/connections/{connection_id}/conversations", {
          params: {
            path: { connection_id: connectionId },
            query: { search: search || undefined, cursor: pageParam },
          },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
}

/** A thread's turns; off when there is no thread to open. */
export function useThread(threadId: string | null) {
  return useQuery({
    queryKey: ["thread", threadId],
    enabled: threadId !== null,
    // Always read again on opening: turns are added on the Ask page without this copy knowing.
    gcTime: 0,
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/conversations/{conversation_id}", {
          params: { path: { conversation_id: threadId ?? "" } },
        }),
      ),
  });
}

export function useRenameThread(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, title }: { id: string; title: string }) =>
      unwrap(
        await api.PATCH("/v1/conversations/{conversation_id}", {
          params: { path: { conversation_id: id } },
          body: { title },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["threads", connectionId] }),
  });
}

export function useDeleteThread(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      const result = await api.DELETE("/v1/conversations/{conversation_id}", {
        params: { path: { conversation_id: id } },
      });
      if (!result.response.ok) {
        unwrap(result);
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["threads", connectionId] }),
  });
}

/** A stored turn as the page shows it. Rows are never stored, so an answer comes without them
 * and offers to run its SQL again. */
export function fromSaved(saved: SavedTurn): Turn {
  return {
    ...newTurn(saved.id, saved.question),
    status: saved.outcome === "answer" ? "answered" : "ended",
    earlier: true,
    traceId: saved.trace_id ?? null,
    standalone: saved.standalone_question,
    sql: saved.sql ?? null,
    refusal: saved.outcome === "refusal" ? (saved.reason ?? "no reason was kept") : null,
    schemaAnswer:
      saved.outcome === "schema_answer"
        ? { text: saved.text ?? "", tables: saved.tables ?? [], follow_ups: saved.options ?? [] }
        : null,
    clarification:
      saved.outcome === "clarification"
        ? {
            question: saved.question,
            clarifying_question: saved.clarifying_question ?? "",
            options: saved.options ?? [],
            reason: saved.reason ?? "",
            sql: saved.sql ?? null,
            trace_id: saved.trace_id ?? "",
          }
        : null,
    proposedEarlier: saved.outcome === "write_proposal",
  };
}
