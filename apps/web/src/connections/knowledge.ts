import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";

export type Schema = components["schemas"]["SchemaOut"];
export type Table = components["schemas"]["TableOut"];
export type Relationship = components["schemas"]["RelationshipOut"];
export type Term = components["schemas"]["TermOut"];
export type TermIn = components["schemas"]["TermIn"];
export type VerifiedQuery = components["schemas"]["QueryOut"];

function path(connectionId: string) {
  return { params: { path: { connection_id: connectionId } } };
}

/** The active version's tables and relationships; off until the schema has been read. */
export function useSchema(connectionId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["schema", connectionId],
    enabled,
    queryFn: async () =>
      unwrap(await api.GET("/v1/connections/{connection_id}/schema", path(connectionId))),
  });
}

/** An empty description clears it; the next refresh describes the table again. */
export function useEditDescription(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ table, description }: { table: string; description: string }) =>
      unwrap(
        await api.PATCH("/v1/connections/{connection_id}/tables/{table_ref}", {
          params: { path: { connection_id: connectionId, table_ref: table } },
          body: { description },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["schema", connectionId] }),
  });
}

export function useDecideRelationship(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, confirmed }: { id: string; confirmed: boolean }) =>
      unwrap(
        await api.PATCH("/v1/connections/{connection_id}/relationships/{relationship_id}", {
          params: { path: { connection_id: connectionId, relationship_id: id } },
          body: { confirmed },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["schema", connectionId] }),
  });
}

export function useGlossary(connectionId: string) {
  return useQuery({
    queryKey: ["glossary", connectionId],
    queryFn: async () =>
      unwrap(await api.GET("/v1/connections/{connection_id}/glossary", path(connectionId))),
  });
}

export function useAddTerm(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: TermIn) =>
      unwrap(
        await api.POST("/v1/connections/{connection_id}/glossary", {
          ...path(connectionId),
          body,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["glossary", connectionId] }),
  });
}

/** `name` is what the term is called now; `body.term` may rename it. */
export function useEditTerm(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ name, body }: { name: string; body: TermIn }) =>
      unwrap(
        await api.PATCH("/v1/connections/{connection_id}/glossary/{term}", {
          params: { path: { connection_id: connectionId, term: name } },
          body,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["glossary", connectionId] }),
  });
}

export function useRemoveTerm(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (term: string) => {
      const { error, response } = await api.DELETE(
        "/v1/connections/{connection_id}/glossary/{term}",
        { params: { path: { connection_id: connectionId, term } } },
      );
      unwrap({ data: null, error, response });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["glossary", connectionId] }),
  });
}

/** Admins only: the API answers 403 to anyone else. */
export function useVerifiedQueries(connectionId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["verified-queries", connectionId],
    enabled,
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/connections/{connection_id}/verified-queries", path(connectionId)),
      ),
  });
}

/** Either a question with its SQL, or the trace of an answer marked right. */
export function useAddVerifiedQuery(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: { question: string; sql: string } | { trace_id: string }) =>
      unwrap(
        await api.POST("/v1/connections/{connection_id}/verified-queries", {
          ...path(connectionId),
          body,
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["verified-queries", connectionId] }),
  });
}

export function useRemoveVerifiedQuery(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (queryId: string) => {
      const { error, response } = await api.DELETE(
        "/v1/connections/{connection_id}/verified-queries/{query_id}",
        { params: { path: { connection_id: connectionId, query_id: queryId } } },
      );
      unwrap({ data: null, error, response });
    },
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["verified-queries", connectionId] }),
  });
}
