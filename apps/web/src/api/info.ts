import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";

export type Info = components["schemas"]["Info"];

/** What an API that can't say runs as: the full app, nothing suggested. */
export const FULL: Info = {
  mode: "full",
  connect_own_database: true,
  sample_name: null,
  try_these: [],
};

/** The API's mode and suggested questions (`GET /v1/info`, public). Fixed while the API runs,
 * so it is asked for once. If it can't be read the app behaves as the full app, which shows
 * more controls but no API ever accepts them in a demo. */
export function useInfo(): Info {
  const info = useQuery({
    queryKey: ["info"],
    queryFn: async () => unwrap(await api.GET("/v1/info")),
    staleTime: Infinity,
    retry: false,
  });
  return info.data ?? FULL;
}

/** Demo mode: connect the workspace to the sample database and start reading it. */
export function useConnectSample() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/v1/demo/sample")),
    onSuccess: (connection) => {
      queryClient.setQueryData(["connections", connection.id], connection);
      void queryClient.invalidateQueries({ queryKey: ["connections"], exact: true });
    },
  });
}
