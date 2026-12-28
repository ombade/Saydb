import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";

export type SqlResult = components["schemas"]["SqlOut"];
export type HistoryEntry = components["schemas"]["HistoryEntry"];
export type SavedQuery = components["schemas"]["SavedQueryOut"];

const PAGE = 50;

function path(connectionId: string) {
  return { path: { connection_id: connectionId } };
}

export function useRunSql(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ sql, signal }: { sql: string; signal?: AbortSignal }): Promise<SqlResult> =>
      unwrap(
        await api.POST("/v1/connections/{connection_id}/sql", {
          params: path(connectionId),
          body: { sql },
          signal,
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["sql-history", connectionId] }),
  });
}

export function useSqlHistory(connectionId: string) {
  return useInfiniteQuery({
    queryKey: ["sql-history", connectionId],
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/v1/connections/{connection_id}/sql/history", {
          params: { ...path(connectionId), query: { before: pageParam, limit: PAGE } },
        }),
      ),
    getNextPageParam: (last) => (last.length === PAGE ? last.at(-1)?.id : undefined),
  });
}

export function useClearHistory(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const result = await api.DELETE("/v1/connections/{connection_id}/sql/history", {
        params: path(connectionId),
      });
      if (!result.response.ok) {
        unwrap(result);
      }
    },
    onSuccess: () => queryClient.resetQueries({ queryKey: ["sql-history", connectionId] }),
  });
}

export function useSavedQueries(connectionId: string) {
  return useQuery({
    queryKey: ["saved-queries", connectionId],
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/connections/{connection_id}/sql/saved", { params: path(connectionId) }),
      ),
  });
}

export function useSaveQuery(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (query: { name: string; sql: string }) =>
      unwrap(
        await api.POST("/v1/connections/{connection_id}/sql/saved", {
          params: path(connectionId),
          body: query,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["saved-queries", connectionId] }),
  });
}

export function useDeleteSaved(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (queryId: string) => {
      const result = await api.DELETE("/v1/connections/{connection_id}/sql/saved/{query_id}", {
        params: { path: { connection_id: connectionId, query_id: queryId } },
      });
      if (!result.response.ok) {
        unwrap(result);
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["saved-queries", connectionId] }),
  });
}

/** The unsaved text per connection, so changing tab doesn't lose it. Kept with the cached
 * answers, which signing out clears, and not in browser storage: SQL can hold personal values. */
export function useDraft(connectionId: string) {
  const queryClient = useQueryClient();
  const key = ["sql-draft", connectionId];
  queryClient.setQueryDefaults(["sql-draft"], { gcTime: Infinity });
  return {
    read: () => queryClient.getQueryData<string>(key) ?? "",
    write: (text: string) => {
      queryClient.setQueryData(key, text);
    },
  };
}
