import { type CSSProperties, type RefObject, useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { newChartId } from "@/dashboards/builder/layout";
import { ChartCard, type CardChanges } from "@/dashboards/page/ChartCard";
import {
  changeChart,
  duplicateChart,
  moveChart,
  MAX_HEIGHT,
  MAX_WIDTH,
  MIN_WIDTH,
  removeChart,
  resizeChart,
  within,
} from "@/dashboards/page/contents";
import {
  type Positions,
  positions,
  settle,
  startMove,
  startResize,
  type Trial,
} from "@/dashboards/page/grid-moves";
import { MoveHandle, ResizeHandle } from "@/dashboards/page/handles";
import type { Drop } from "@/dashboards/page/layout";
import {
  type Between,
  type Contents,
  MAX_CHARTS,
  type Selection,
  type StoredChart,
} from "@/dashboards/types";
import { cn } from "@/lib/utils";

const ARRIVED_MS = 700; // the last card of the first load has risen by then

type Change = (update: (contents: Contents) => Contents) => void;

/** The charts in list order on twelve columns; one column on a phone. */
export function Grid({
  dashboardId,
  connectionId,
  charts,
  canEdit,
  range,
  selection,
  isStored,
  onChange,
  onSelect,
}: {
  dashboardId: string;
  connectionId: string;
  charts: StoredChart[];
  canEdit: boolean;
  range: Between | null;
  selection: Selection | null;
  isStored: (chart: StoredChart) => boolean;
  onChange: Change;
  onSelect: (selection: Selection, hasRows: boolean) => void;
}) {
  const grid = useRef<HTMLUListElement>(null);
  const moveHint = useId();
  const resizeHint = useId();
  const [dragged, setDragged] = useState<string | null>(null);
  const [drop, setDrop] = useState<Drop | null>(null);
  const [trial, setTrial] = useState<Trial | null>(null);
  const [said, setSaid] = useState("");
  const [arriving, setArriving] = useState(true);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setArriving(false);
    }, ARRIVED_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, []);
  const [remember, rememberDrawn] = useSettling(grid, charts);

  const changes: CardChanges = {
    change: (id, change) => {
      remember();
      onChange((contents) => changeChart(contents, id, change));
    },
    duplicate:
      charts.length < MAX_CHARTS
        ? (id) => {
            const newId = newChartId(charts.map((chart) => chart.id));
            remember();
            onChange((contents) => duplicateChart(contents, id, newId));
          }
        : null,
    remove: (id) => {
      remember();
      onChange((contents) => removeChart(contents, id));
      setSaid(`${titleOf(charts, id)} removed. Undo brings it back.`);
    },
  };
  const move = (chart: StoredChart, place: number) => {
    const to = within(place, 0, charts.length - 1);
    onChange((contents) => moveChart(contents, chart.id, to));
    setSaid(`${chart.title} is now ${to + 1} of ${charts.length}.`);
  };
  const resize = (chart: StoredChart, width: number, height: number) => {
    onChange((contents) => resizeChart(contents, chart.id, width, height));
    setSaid(sizeText(chart.title, width, height));
  };

  return (
    <>
      <p aria-live="polite" className="sr-only">
        {said}
      </p>
      <p id={moveHint} hidden>
        Drag, or use the arrow keys to move it.
      </p>
      <p id={resizeHint} hidden>
        Drag, or use the arrow keys: left and right for the width, up and down for the height.
      </p>
      <ul
        ref={grid}
        aria-label="Charts"
        className={cn(
          "relative grid auto-rows-[9.5rem] grid-cols-1 gap-4 md:grid-cols-12 print:grid-cols-12",
          arriving && "cascade",
        )}
      >
        {charts.map((chart, index) => (
          <li
            key={chart.id}
            data-slot-of={chart.id}
            className={cn(
              "group/slot relative row-span-(--rows) min-w-0 break-inside-avoid md:col-span-(--columns) print:col-span-(--columns)",
              dragged === chart.id && "z-20 rounded-xl outline-2 outline-dashed outline-border-strong",
            )}
            style={{ "--columns": chart.width, "--rows": chart.height } as CSSProperties}
          >
            <div
              data-card
              className={cn("h-full", dragged === chart.id && "pointer-events-none rounded-xl shadow-2xl")}
            >
              <ChartCard
                key={`${chart.sql}\n${chart.date_column ?? ""}`}
                dashboardId={dashboardId}
                connectionId={connectionId}
                chart={chart}
                range={range}
                filters={selection && selection.chartId !== chart.id ? selection.filters : NO_FILTERS}
                selected={selection?.chartId === chart.id ? selection : null}
                stored={isStored(chart)}
                changes={canEdit ? changes : null}
                onSelect={onSelect}
                grip={
                  canEdit ? (
                    <MoveHandle
                      title={chart.title}
                      hintId={moveHint}
                      onStep={(step) => {
                        remember();
                        move(chart, index + step);
                      }}
                      onStart={(event, handle) => {
                        if (!grid.current) {
                          return;
                        }
                        setDragged(chart.id);
                        startMove(event, handle, grid.current, chart.id, {
                          onDrop: setDrop,
                          onEnd: (landed, drawn) => {
                            setDragged(null);
                            setDrop(null);
                            if (landed) {
                              rememberDrawn(drawn);
                              move(chart, landed.place);
                            }
                          },
                        });
                      }}
                    />
                  ) : null
                }
              />
            </div>
            {drop?.beside === chart.id ? <DropLine after={drop.after} /> : null}
            {trial?.id === chart.id ? <Outline trial={trial} /> : null}
            {canEdit ? (
              <ResizeHandle
                title={chart.title}
                hintId={resizeHint}
                onStep={(step) => {
                  remember();
                  resize(
                    chart,
                    within(chart.width + step.width, MIN_WIDTH, MAX_WIDTH),
                    within(chart.height + step.height, 1, MAX_HEIGHT),
                  );
                }}
                onStart={(event, handle) => {
                  if (!grid.current) {
                    return;
                  }
                  startResize(event, handle, grid.current, chart, {
                    onTry: setTrial,
                    onEnd: (chosen) => {
                      setTrial(null);
                      if (chosen) {
                        remember();
                        resize(chart, chosen.width, chosen.height);
                      }
                    },
                  });
                }}
              />
            ) : null}
          </li>
        ))}
      </ul>
    </>
  );
}

const NO_FILTERS: Selection["filters"] = [];

const titleOf = (charts: StoredChart[], id: string) =>
  charts.find((chart) => chart.id === id)?.title ?? "The chart";

function sizeText(title: string, width: number, height: number): string {
  return `${title} is ${width} of 12 columns wide and ${height} ${height === 1 ? "row" : "rows"} high.`;
}

/** Slides the cards to their new places after a change. Call one of the two right before the
 * change: the first takes the places as drawn now, the second ones taken earlier. */
function useSettling(grid: RefObject<HTMLUListElement | null>, charts: StoredChart[]) {
  const before = useRef<Positions | null>(null);
  useLayoutEffect(() => {
    if (grid.current && before.current) {
      settle(grid.current, before.current);
    }
    before.current = null;
  }, [grid, charts]);
  return [
    () => {
      before.current = grid.current ? positions(grid.current) : null;
    },
    (drawn: Positions) => {
      before.current = drawn;
    },
  ] as const;
}

/** Where a dragged card will land: beside a card, or above or below it on a phone. */
function DropLine({ after }: { after: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        "pointer-events-none absolute z-10 rounded-full bg-primary max-md:inset-x-0 max-md:h-1 md:inset-y-0 md:w-1",
        after ? "max-md:-bottom-2.5 md:-right-2.5" : "max-md:-top-2.5 md:-left-2.5",
      )}
    />
  );
}

function Outline({ trial }: { trial: Trial }) {
  return (
    <span
      aria-hidden
      className="pointer-events-none absolute top-0 left-0 z-20 flex items-end justify-end rounded-xl border-2 border-primary bg-primary/10 p-3 transition-[width,height] duration-100"
      style={trial.outline}
    >
      <span className="rounded-md bg-primary px-2 py-0.5 text-xs font-medium text-primary-foreground">
        {trial.width} × {trial.height}
      </span>
    </span>
  );
}
