import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { useIsAdmin } from "@/auth/session";
import { ChartView } from "@/charts/ChartView";
import { ErrorNote } from "@/components/ErrorNote";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import type { ChartData, StoredChart } from "@/dashboards/types";
import { cn } from "@/lib/utils";

type Day = components["schemas"]["DayUsage"];
type Measure = "questions" | "tokens";

const DAYS = 30;
const DAY_MS = 86_400_000;
const NEARLY = 0.8;
const MEASURES: { id: Measure; label: string }[] = [
  { id: "questions", label: "Questions" },
  { id: "tokens", label: "Tokens" },
];

/** Today's questions and tokens against the daily limits, and the last 30 days (LLD 13.2). */
export function UsagePage() {
  const admin = useIsAdmin();
  const usage = useQuery({
    queryKey: ["usage"],
    enabled: admin,
    queryFn: async () => unwrap(await api.GET("/v1/usage")),
  });
  if (!admin) {
    return <EmptyState title="Only admins see usage.">Ask an admin of your workspace.</EmptyState>;
  }
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Usage</h1>
      {usage.isError ? <ErrorNote error={usage.error} /> : null}
      {usage.isPending ? <Skeleton /> : null}
      {usage.data ? (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            <Limit label="Questions today" used={usage.data.today.questions} limit={usage.data.daily_questions} left={usage.data.questions_left} />
            <Limit label="Tokens today" used={usage.data.today.tokens} limit={usage.data.daily_tokens} left={usage.data.tokens_left} />
          </div>
          <p className="text-xs text-muted-foreground">
            Limits are for the whole workspace and start again at midnight UTC.
          </p>
          <History days={usage.data.days} today={usage.data.today.day} />
        </>
      ) : null}
    </div>
  );
}

function Limit({ label, used, limit, left }: { label: string; used: number; limit: number; left: number }) {
  const share = limit > 0 ? Math.min(1, used / limit) : 1;
  return (
    <Card>
      <h2 className="text-muted-foreground">{label}</h2>
      <p className="mt-1 text-3xl font-semibold tabular-nums">{used.toLocaleString()}</p>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={Math.min(used, limit)}
        aria-valuetext={`${used.toLocaleString()} of ${limit.toLocaleString()}`}
        className="mt-4 h-2 overflow-hidden rounded-full bg-muted"
      >
        <div
          className={cn(
            "h-full rounded-full transition-[width] duration-500",
            share >= 1 ? "bg-destructive" : share >= NEARLY ? "bg-warning" : "bg-primary",
          )}
          style={{ width: `${share * 100}%` }}
        />
      </div>
      <p className="mt-2 text-xs text-muted-foreground tabular-nums">
        {left.toLocaleString()} left of {limit.toLocaleString()}
      </p>
    </Card>
  );
}

function History({ days, today }: { days: Day[]; today: string }) {
  const [measure, setMeasure] = useState<Measure>("questions");
  const label = measure === "questions" ? "Questions" : "Tokens";
  const [chart, data] = useMemo(() => chartOf(everyDay(days, today), measure, label), [days, today, measure, label]);
  if (days.length === 0) {
    return <EmptyState title="No questions yet.">Each day with a question gets a bar here.</EmptyState>;
  }
  return (
    <section aria-labelledby="history" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="history" className="text-lg font-semibold">
          Last {DAYS} days
        </h2>
        <div role="group" aria-label="Show" className="flex gap-1">
          {MEASURES.map((item) => (
            <button
              key={item.id}
              type="button"
              aria-pressed={measure === item.id}
              onClick={() => {
                setMeasure(item.id);
              }}
              className={cn(
                "rounded-md px-3 py-1.5 text-sm transition-colors duration-150 outline-none focus-visible:ring-2 focus-visible:ring-ring",
                measure === item.id ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>
      <Card className="h-72">
        <ChartView key={measure} chart={chart} data={data} />
      </Card>
      <details className="text-sm">
        <summary className="w-fit cursor-pointer text-muted-foreground">Show as a table</summary>
        <table className="mt-2 w-full text-left">
          <thead className="text-xs text-muted-foreground">
            <tr>
              <th className="py-1 font-medium">Day</th>
              <th className="py-1 text-right font-medium">Questions</th>
              <th className="py-1 text-right font-medium">Model calls</th>
              <th className="py-1 text-right font-medium">Tokens</th>
            </tr>
          </thead>
          <tbody>
            {days.map((day) => (
              <tr key={day.day} className="border-t border-border">
                <td className="py-1">{day.day}</td>
                <td className="py-1 text-right tabular-nums">{day.questions.toLocaleString()}</td>
                <td className="py-1 text-right tabular-nums">{day.llm_calls.toLocaleString()}</td>
                <td className="py-1 text-right tabular-nums">{day.tokens.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </section>
  );
}

/** The API leaves out days without use. The chart needs them, or a quiet week would vanish. */
export function everyDay(days: Day[], today: string): Day[] {
  const known = new Map(days.map((day) => [day.day, day]));
  const last = Date.parse(today);
  return Array.from({ length: DAYS }, (_, index) => {
    const day = new Date(last - (DAYS - 1 - index) * DAY_MS).toISOString().slice(0, 10);
    return known.get(day) ?? { day, questions: 0, llm_calls: 0, tokens: 0 };
  });
}

function chartOf(days: Day[], measure: Measure, title: string): [StoredChart, ChartData] {
  return [
    {
      id: `usage-${measure}`,
      title: `${title} per day`,
      kind: "bar",
      sql: "",
      x: "day",
      y: [measure],
      series: null,
      date_column: null,
      format: "number",
      width: 12,
      height: 2,
    },
    {
      columns: [
        { name: "day", column: null, unit: "day" },
        { name: measure, column: null, unit: null },
      ],
      // Nothing instead of 0: a row of zeros would only be noise.
      rows: days.map((day) => [day.day, day[measure] || null]),
      truncated: false,
      sql: "",
      elapsed_ms: 0,
      warnings: [],
      range_applied: null,
      narrowed_by: [],
      has_rows_behind: false,
    },
  ];
}
