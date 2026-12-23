import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { ME_KEY } from "@/auth/session";

export type Member = components["schemas"]["MemberOut"];
export type Invite = components["schemas"]["InviteOut"];
export type Role = Member["role"];
export type MemberTables = components["schemas"]["MemberTables"];

const MEMBERS = ["members"] as const;
const INVITES = ["invites"] as const;

export function useMembers(enabled = true) {
  return useQuery({
    queryKey: MEMBERS,
    enabled,
    queryFn: async () => unwrap(await api.GET("/v1/members")),
  });
}

export function useChangeRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ userId, role }: { userId: string; role: Role }) =>
      unwrap(
        await api.PATCH("/v1/members/{user_id}", {
          params: { path: { user_id: userId } },
          body: { role },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: MEMBERS });
      // The caller may have changed their own role.
      void queryClient.invalidateQueries({ queryKey: ME_KEY });
    },
  });
}

export function useRemoveMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (userId: string) => {
      const { error, response } = await api.DELETE("/v1/members/{user_id}", {
        params: { path: { user_id: userId } },
      });
      unwrap({ data: null, error, response });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: MEMBERS }),
  });
}

export function useInvites() {
  return useQuery({
    queryKey: INVITES,
    queryFn: async () => unwrap(await api.GET("/v1/invites")),
  });
}

/** The answer holds the token, which the API shows only this once. */
export function useCreateInvite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (role: Role) => unwrap(await api.POST("/v1/invites", { body: { role } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: INVITES }),
  });
}

export function useWithdrawInvite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (inviteId: string) => {
      const { error, response } = await api.DELETE("/v1/invites/{invite_id}", {
        params: { path: { invite_id: inviteId } },
      });
      unwrap({ data: null, error, response });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: INVITES }),
  });
}

/** Joining switches the session to the new workspace, so everything cached belongs to the old
 * one and is dropped. */
export function useAcceptInvite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (token: string) =>
      unwrap(await api.POST("/v1/invites/accept", { body: { token } })),
    onSuccess: () => {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== ME_KEY[0] });
      void queryClient.invalidateQueries({ queryKey: ME_KEY });
    },
  });
}

export function usePermissions(connectionId: string | null) {
  return useQuery({
    queryKey: ["permissions", connectionId],
    enabled: connectionId !== null,
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/connections/{connection_id}/permissions", {
          params: { path: { connection_id: connectionId ?? "" } },
        }),
      ),
  });
}

/** Replaces the member's whole list of tables on that connection. */
export function useGrant(connectionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ userId, tables }: { userId: string; tables: string[] }) =>
      unwrap(
        await api.PUT("/v1/connections/{connection_id}/permissions", {
          params: { path: { connection_id: connectionId } },
          body: { user_id: userId, tables },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["permissions", connectionId] }),
  });
}
