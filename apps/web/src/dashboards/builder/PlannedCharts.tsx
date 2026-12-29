import type { CSSProperties } from "react";

import { KINDS } from "@/dashboards/builder/kinds";
import type { PlannedChart } from "@/dashboards/types";
import { cn } from "@/lib/utils";
import { hueFor } from "@/play/hue";
import { SqlCode } from "@/sql/SqlCode";

/** Names each chart of a plan by its title, so a tick outlives a new plan. A title that comes
 * twice gets a number, or one tick would move both. */
export function chartKeys(charts: PlannedChart[]): string[] {
  return charts.map((chart, index) => {
    const before = charts.slice(0, index).filter(({ title }) => title === chart.title).length;
    return before === 0 ? chart.title : `${chart.title} #${before + 1}`;
  });
}

/** The planned charts to tick. None of their queries has run. */
export function PlannedCharts({
  charts,
  unticked,
  dialect,
  onChange,
}: {
  charts: PlannedChart[];
  unticked: string[];
  dialect: string | undefined;
  onChange: (unticked: string[]) => void;
}) {
  const keys = chartKeys(charts);
  return (
    <ul className="cascade grid gap-3 lg:grid-cols-2">
      {charts.map((chart, index) => {
        const key = keys[index] ?? chart.title;
        const ticked = !unticked.includes(key);
        const { name, Icon } = KINDS[chart.kind];
        return (
          <li
            key={key}
            style={{ "--hue": hueFor(chart.kind) } as CSSProperties}
            className={cn(
              "group min-w-0 self-start rounded-xl border bg-card text-sm transition duration-150 hover:border-border-strong",
              ticked ? "border-border" : "border-dashed border-border-strong",
            )}
          >
            <label className="flex cursor-pointer items-center gap-3 p-3">
              <input
                type="checkbox"
                className="size-4 shrink-0"
                checked={ticked}
                onChange={() => {
                  onChange(ticked ? [...unticked, key] : unticked.filter((other) => other !== key));
                }}
              />
              <span
                aria-hidden
                className={cn(
                  "flex size-9 shrink-0 items-center justify-center rounded-lg transition-transform duration-200 group-hover:scale-110 group-hover:-rotate-6",
                  ticked
                    ? "bg-[oklch(0.72_0.15_var(--hue)/0.18)] text-[oklch(0.62_0.16_var(--hue))]"
                    : "bg-muted text-muted-foreground",
                )}
              >
                <Icon className="size-4" />
              </span>
              <span className="min-w-0">
                <span className={cn("block font-medium wrap-anywhere", !ticked && "text-muted-foreground")}>
                  {chart.title}
                </span>
                <span className="block text-xs text-muted-foreground first-letter:uppercase">{name}</span>
              </span>
            </label>
            <details className="border-t border-border">
              <summary aria-label={`Show SQL of ${chart.title}`} className="px-3 py-2 text-xs text-muted-foreground">
                Show SQL
              </summary>
              {/* Focusable, so the arrow keys can scroll a long query. */}
              <div
                role="region"
                aria-label={`SQL of ${chart.title}`}
                tabIndex={0}
                className="max-h-64 overflow-auto rounded-b-xl border-t border-border bg-muted/50 outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
              >
                <SqlCode sql={chart.sql} dialect={dialect} className="w-max min-w-full overflow-visible p-3" />
              </div>
            </details>
          </li>
        );
      })}
    </ul>
  );
}
