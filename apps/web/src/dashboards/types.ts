import type { components } from "@/api/schema";

type Schemas = components["schemas"];

export type Dashboard = Schemas["DashboardOut"];
export type DashboardSummary = Schemas["DashboardSummary"];
export type StoredChart = Schemas["StoredChart"];
export type PlannedChart = Schemas["Chart"];
export type ChartKind = PlannedChart["kind"];
export type DateRange = Schemas["DateRange"];
export type ChartData = Schemas["ChartData"];
export type ClickedValue = Schemas["ClickedValue"];
export type RowsBehind = Schemas["RowsBehind"];
export type Form = Schemas["Form"];
export type FormAnswer = Schemas["FormAnswer"];
export type DashboardPlan = Schemas["DashboardPlan"];
export type DashboardEdit = Schemas["DashboardEdit"];

/** Whole days, both included. What a run of a chart takes. */
export type Between = Schemas["Between"];

/** The part of a dashboard that is saved, and that Undo goes back through. */
export interface Contents {
  title: string;
  range: DateRange;
  charts: StoredChart[];
}

/** A value someone clicked in a chart. `filters` narrow the other charts; a heat map cell gives
 * two. `label` is the value as shown, such as "Action" or "Mar 2022". */
export interface Selection {
  chartId: string;
  label: string;
  filters: ClickedValue[];
}

export const MAX_CHARTS = 24;
