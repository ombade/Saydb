import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";

export type Connection = components["schemas"]["ConnectionOut"];
export type ConnectionDetail = components["schemas"]["ConnectionDetail"];
export type NewConnection = components["schemas"]["NewConnection"];
export type CheckOut = components["schemas"]["CheckOut"];
export type IngestOut = components["schemas"]["IngestOut"];
export type IngestRequest = components["schemas"]["IngestRequest"];
export type Job = components["schemas"]["JobOut"];

const POLL_MS = 1_000;

export function isActive(job: Job | null | undefined): boolean {
  return job?.state === "queued" || job?.state === "running";
}

export function useConnections() {
  return useQuery({
    queryKey: ["connections"],
    queryFn: async () => unwrap(await api.GET("/v1/connections")),
  });
}

export function useConnection(connectionId: string) {
  return useQuery({
    queryKey: ["connections", connectionId],
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/connections/{connection_id}", {
          params: { path: { connection_id: connectionId } },
        }),
      ),
  });
}

export function useCheckConnection() {
  return useMutation({
    mutationFn: async (body: NewConnection) =>
      unwrap(await api.POST("/v1/connections/check", { body })),
  });
}

export function useCreateConnection() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: NewConnection) => unwrap(await api.POST("/v1/connections", { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["connections"] }),
  });
}

/** Ask for the estimate (`confirm: false`) or start reading the schema (`confirm: true`). */
export function useIngest(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: IngestRequest) =>
      unwrap(
        await api.POST("/v1/connections/{connection_id}/ingest", {
          params: { path: { connection_id: connectionId } },
          body,
        }),
      ),
    onSuccess: (result) => {
      if (result.job) {
        queryClient.setQueryData(["jobs", result.job.id], result.job);
        void queryClient.invalidateQueries({ queryKey: ["connections", connectionId] });
      }
    },
  });
}

/** A job, asked for again every second while it is queued or running. */
export function useJob(jobId: string | null, onFinished?: () => void) {
  return useQuery({
    queryKey: ["jobs", jobId],
    enabled: jobId !== null,
    queryFn: async () => {
      const job = unwrap(
        await api.GET("/v1/jobs/{job_id}", { params: { path: { job_id: jobId ?? "" } } }),
      );
      if (!isActive(job)) {
        onFinished?.();
      }
      return job;
    },
    refetchInterval: (query) => (isActive(query.state.data) ? POLL_MS : false),
  });
}

export function useCancelJob() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (jobId: string) =>
      unwrap(await api.POST("/v1/jobs/{job_id}/cancel", { params: { path: { job_id: jobId } } })),
    onSuccess: (job) => queryClient.setQueryData(["jobs", job.id], job),
  });
}
