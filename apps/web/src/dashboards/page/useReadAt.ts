import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useSyncExternalStore } from "react";

/** When the oldest data on the page was read, in milliseconds; 0 before there is any. */
export function useReadAt(dashboardId: string): number {
  const cache = useQueryClient().getQueryCache();
  return useSyncExternalStore(
    useCallback((changed: () => void) => cache.subscribe(changed), [cache]),
    () => {
      const times = cache
        .findAll({ queryKey: ["chart", dashboardId], type: "active" })
        .map((query) => query.state.dataUpdatedAt)
        .filter((time) => time > 0);
      return times.length > 0 ? Math.min(...times) : 0;
    },
  );
}
