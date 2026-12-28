import type { ChartData, PlannedChart, Selection, StoredChart } from "@/dashboards/types";

export interface ChartViewProps {
  chart: StoredChart;
  data: ChartData;
  /** For a number: the figure of the period before, if there is one to compare with. */
  before?: number | null;
  /** The value of this chart that is selected; the others are dimmed. */
  selected?: Selection | null;
  /** Called with a clicked value. Only columns the API gave a `column` can be clicked. */
  onSelect?: (selection: Selection) => void;
}

/** Draws one chart to fill its parent. */
export function ChartView({ chart }: ChartViewProps) {
  return <p>{(chart satisfies PlannedChart).title}</p>;
}
