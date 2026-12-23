import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiError, type Me, unwrap } from "@/api/client";

export const ME_KEY = ["me"] as const;

/** Who is signed in; `null` when nobody is (the API answers 401). */
export async function fetchMe(): Promise<Me | null> {
  const result = await api.GET("/v1/me");
  if (result.response.status === 401) {
    return null;
  }
  return unwrap(result);
}

export function useMe() {
  return useQuery({ queryKey: ME_KEY, queryFn: fetchMe, retry: false, staleTime: 60_000 });
}

export function useSignOut() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const result = await api.POST("/v1/auth/logout");
      if (!result.response.ok) {
        unwrap(result);
      }
    },
    onSuccess: () => {
      // Drop every cached answer, so the next person on this browser sees none of it.
      queryClient.clear();
      queryClient.setQueryData(ME_KEY, null);
    },
  });
}

interface TestLogin {
  github_id: number;
  login: string;
}

/** Sign in without GitHub. Only works when the API runs with DBSAY_API_TEST_LOGIN=true. */
export function useTestSignIn() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (person: TestLogin) => {
      const response = await fetch(`${window.location.origin}/api/v1/auth/test-login`, {
        method: "POST",
        headers: { "content-type": "application/json", "x-requested-with": "dbsay" },
        body: JSON.stringify(person),
      });
      if (!response.ok) {
        const body = (await response.json()) as { error: ConstructorParameters<typeof ApiError>[1] };
        throw new ApiError(response.status, body.error);
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ME_KEY }),
  });
}

/** Whether the signed-in person is an admin of the current workspace; false while loading. */
export function useIsAdmin(): boolean {
  return useMe().data?.role === "admin";
}
