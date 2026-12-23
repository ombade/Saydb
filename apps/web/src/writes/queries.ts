import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";

export type WriteRequest = components["schemas"]["WriteOut"];
export type WriteState = components["schemas"]["WriteState"];

const WRITES = ["writes"] as const;

/** The newest 100 write requests the caller may see; only those in `state` when given. */
export function useWrites(state: WriteState | null) {
  return useQuery({
    queryKey: [...WRITES, state],
    queryFn: async () =>
      unwrap(await api.GET("/v1/writes", { params: { query: state ? { state } : {} } })),
  });
}

function useWriteAction<T>(call: (variables: T) => Promise<WriteRequest>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: call,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: WRITES }),
  });
}

/** The approval names the statement's hash, so it can't apply to a statement changed since. */
export function useApprove() {
  return useWriteAction(async ({ id, sqlHash }: { id: string; sqlHash: string }) =>
    unwrap(
      await api.POST("/v1/writes/{request_id}/approve", {
        params: { path: { request_id: id } },
        body: { sql_hash: sqlHash },
      }),
    ),
  );
}

export function useReject() {
  return useWriteAction(async (id: string) =>
    unwrap(
      await api.POST("/v1/writes/{request_id}/reject", { params: { path: { request_id: id } } }),
    ),
  );
}

/** `key` must stay the same when the same click is retried, so the API can tell a retry from a
 * second request. The write runs at most once either way. */
export function useExecute() {
  return useWriteAction(async ({ id, key }: { id: string; key: string }) =>
    unwrap(
      await api.POST("/v1/writes/{request_id}/execute", {
        params: { path: { request_id: id }, header: { "idempotency-key": key } },
      }),
    ),
  );
}
