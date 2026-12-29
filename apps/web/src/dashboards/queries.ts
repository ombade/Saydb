import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import type {
  Between,
  ChartData,
  ClickedValue,
  Contents,
  Dashboard,
  FormAnswer,
  StoredChart,
} from "@/dashboards/types";

const LIST = ["dashboards"];
const AT_ONCE = 3; // a dashboard has many charts, and they all read one customer database

const timezone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;
const one = (dashboardId: string) => ["dashboard", dashboardId];
const byId = (dashboardId: string) => ({ path: { dashboard_id: dashboardId } });

let running = 0;
const waiting: (() => void)[] = [];

/** Runs at most AT_ONCE tasks at a time, in the order they came. */
async function inTurn<Result>(task: () => Promise<Result>): Promise<Result> {
  if (running >= AT_ONCE) {
    await new Promise<void>((resolve) => waiting.push(resolve));
  } else {
    running += 1;
  }
  try {
    return await task();
  } finally {
    const next = waiting.shift();
    if (next) {
      next(); // takes over this place
    } else {
      running -= 1;
    }
  }
}

export function useDashboards() {
  return useQuery({
    queryKey: LIST,
    queryFn: async () => unwrap(await api.GET("/v1/dashboards")),
  });
}

export function useDashboard(dashboardId: string) {
  return useQuery({
    queryKey: one(dashboardId),
    queryFn: async () =>
      unwrap(await api.GET("/v1/dashboards/{dashboard_id}", { params: byId(dashboardId) })),
  });
}

/** One chart's data. It is read when the chart appears and when someone asks for it, never on a
 * timer or on returning to the tab. While a new range or filter loads, the old data stays.
 * The API runs the saved SQL, so pass `enabled: false` until a new or changed chart is saved.
 * `sql` is in the key, so a change of type or size alone doesn't run the query again. */
export function useChartData(
  dashboardId: string,
  chart: Pick<StoredChart, "id" | "sql" | "date_column">,
  asked: { range: Between | null; filters: ClickedValue[] },
  enabled = true,
) {
  return useQuery({
    queryKey: ["chart", dashboardId, chart.id, chart.sql, chart.date_column, asked],
    enabled,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<ChartData> =>
      inTurn(async () =>
        unwrap(
          await api.POST("/v1/dashboards/{dashboard_id}/charts/{chart_id}/run", {
            params: { path: { dashboard_id: dashboardId, chart_id: chart.id } },
            body: { range: asked.range, filters: asked.filters },
            signal,
          }),
        ),
      ),
  });
}

/** Reads every chart of the dashboard again. */
export function useRefreshCharts(dashboardId: string) {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["chart", dashboardId] });
}

export function useRowsBehind(dashboardId: string) {
  return useMutation({
    mutationFn: async (asked: {
      chartId: string;
      range: Between | null;
      filters: ClickedValue[];
    }) =>
      unwrap(
        await api.POST("/v1/dashboards/{dashboard_id}/charts/{chart_id}/rows", {
          params: { path: { dashboard_id: dashboardId, chart_id: asked.chartId } },
          body: { range: asked.range, filters: asked.filters },
        }),
      ),
  });
}

/** A form with questions, or a plan. Counts as one question against the daily limit. */
export function usePlanDashboard() {
  return useMutation({
    mutationFn: async (asked: {
      connectionId: string;
      request: string;
      answers?: FormAnswer[];
      skipQuestions?: boolean;
      signal?: AbortSignal;
    }) =>
      unwrap(
        await api.POST("/v1/connections/{connection_id}/dashboards/plan", {
          params: { path: { connection_id: asked.connectionId } },
          body: {
            request: asked.request,
            answers: asked.answers ?? [],
            skip_questions: asked.skipQuestions ?? false,
            timezone: timezone(),
          },
          signal: asked.signal,
        }),
      ),
  });
}

export function useCreateDashboard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["NewDashboard"]): Promise<Dashboard> =>
      unwrap(await api.POST("/v1/dashboards", { body })),
    onSuccess: (made) => {
      queryClient.setQueryData(one(made.id), made);
      return queryClient.invalidateQueries({ queryKey: LIST });
    },
  });
}

/** Saves title, range and charts. Fails with code `conflict` if someone saved in between. */
export function useSaveDashboard(dashboardId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: Contents & { version: number }): Promise<Dashboard> =>
      unwrap(
        await api.PUT("/v1/dashboards/{dashboard_id}", { params: byId(dashboardId), body }),
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData(one(dashboardId), saved);
      return queryClient.invalidateQueries({ queryKey: LIST });
    },
  });
}

/** Changes in plain English. The reply is a proposal: the caller applies and saves it. */
export function useEditInWords(dashboardId: string) {
  return useMutation({
    mutationFn: async (asked: { request: string; charts: StoredChart[] }) =>
      unwrap(
        await api.POST("/v1/dashboards/{dashboard_id}/edit", {
          params: byId(dashboardId),
          body: { ...asked, timezone: timezone() },
        }),
      ),
  });
}

export function useShareDashboard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, shared }: { id: string; shared: boolean }) =>
      unwrap(
        await api.PUT("/v1/dashboards/{dashboard_id}/sharing", {
          params: byId(id),
          body: { shared },
        }),
      ),
    onSuccess: (changed) => {
      queryClient.setQueryData(one(changed.id), changed);
      return queryClient.invalidateQueries({ queryKey: LIST });
    },
  });
}

export function useCopyDashboard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string): Promise<Dashboard> =>
      unwrap(await api.POST("/v1/dashboards/{dashboard_id}/copy", { params: byId(id) })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIST }),
  });
}

export function useDeleteDashboard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      const result = await api.DELETE("/v1/dashboards/{dashboard_id}", { params: byId(id) });
      if (!result.response.ok) {
        unwrap(result);
      }
    },
    onSuccess: (_, id) => {
      queryClient.removeQueries({ queryKey: one(id) });
      return queryClient.invalidateQueries({ queryKey: LIST });
    },
  });
}
