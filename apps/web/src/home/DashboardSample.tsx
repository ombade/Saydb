import { ChartView } from "@/charts/ChartView";
import type { ChartData, StoredChart } from "@/dashboards/types";

const LOOK = { x: null, series: null, date_column: null, format: "money", width: 6, height: 2 } as const;

function data(columns: string[], rows: unknown[][]): ChartData {
  return {
    columns: columns.map((name) => ({ name, column: null, unit: null })),
    rows,
    truncated: false,
    sql: "",
    elapsed_ms: 0,
    warnings: [],
    range_applied: null,
    narrowed_by: [],
    has_rows_behind: false,
  };
}

/** Real figures from the Pagila sample database, recorded on 29 Dec 2026. */
const SAMPLE: { chart: StoredChart; data: ChartData }[] = [
  {
    chart: { ...LOOK, id: "months", title: "Revenue by month", kind: "area", sql: "", x: "month", y: ["revenue"] },
    data: data(
      ["month", "revenue"],
      [
        ["2022-01-01", "3094.78"],
        ["2022-02-01", "10164.97"],
        ["2022-03-01", "11413.86"],
        ["2022-04-01", "10759.52"],
        ["2022-05-01", "11347.28"],
        ["2022-06-01", "10923.45"],
        ["2022-07-01", "9712.65"],
      ],
    ),
  },
  {
    chart: { ...LOOK, id: "categories", title: "Revenue by category", kind: "bar", sql: "", x: "category", y: ["revenue"] },
    data: data(
      ["category", "revenue"],
      [
        ["Foreign", "10507.67"],
        ["Children", "10437.05"],
        ["Animation", "10369.55"],
        ["Documentary", "10307.29"],
        ["Action", "10289.60"],
        ["Music", "10188.81"],
      ],
    ),
  },
];

/** Two charts to hover over, drawn by the same code as a real dashboard. */
export function DashboardSample() {
  return (
    <div className="grid gap-4 md:grid-cols-2">
      {SAMPLE.map((sample) => (
        <article
          key={sample.chart.id}
          aria-label={sample.chart.title}
          className="flex h-72 min-w-0 flex-col gap-2 rounded-xl border border-border bg-card p-4 text-sm"
        >
          <h3 className="font-medium">{sample.chart.title}</h3>
          <div className="min-h-0 flex-1">
            <ChartView chart={sample.chart} data={sample.data} />
          </div>
        </article>
      ))}
    </div>
  );
}
