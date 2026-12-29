import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api, ApiError, unwrap } from "@/api/client";
import { newChartId } from "@/dashboards/builder/layout";
import { type Dashboard, MAX_CHARTS, type StoredChart } from "@/dashboards/types";

export type NewChart = Omit<StoredChart, "id">;

/** Puts a chart at the end of a saved dashboard. It reads the dashboard first, because a save
 * sends all of its charts and the copy in the cache may be old. */
async function append(dashboardId: string, chart: NewChart): Promise<Dashboard> {
  const params = { path: { dashboard_id: dashboardId } };
  const now = unwrap(await api.GET("/v1/dashboards/{dashboard_id}", { params }));
  if (now.charts.length >= MAX_CHARTS) {
    throw new Error(`“${now.title}” already has ${MAX_CHARTS} charts, the most a dashboard holds.`);
  }
  const added = { ...chart, id: newChartId(now.charts.map(({ id }) => id)) };
  return unwrap(
    await api.PUT("/v1/dashboards/{dashboard_id}", {
      params,
      body: { title: now.title, range: now.range, charts: [...now.charts, added], version: now.version },
    }),
  );
}

export function useAddChart() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ dashboardId, chart }: { dashboardId: string; chart: NewChart }) => {
      try {
        return await append(dashboardId, chart);
      } catch (error) {
        // Someone saved between the read and the write. Once more, on top of their version.
        if (error instanceof ApiError && error.code === "conflict") {
          return append(dashboardId, chart);
        }
        throw error;
      }
    },
    onSuccess: (saved) => {
      queryClient.setQueryData(["dashboard", saved.id], saved);
      return queryClient.invalidateQueries({ queryKey: ["dashboards"] });
    },
  });
}
