import { type FocusEvent, type KeyboardEvent, type MouseEvent, type PointerEvent, useEffect, useState } from "react";

import { isSelected } from "@/charts/filters";
import type { ClickedValue, Selection } from "@/dashboards/types";
import { cn } from "@/lib/utils";

export interface TipRow {
  value: string;
  name: string;
  /** A share or a change, after the value. */
  note?: string;
  colour?: string;
}

export interface TipContent {
  title: string;
  rows: TipRow[];
}

/** One thing in a chart that can be pointed at: a bar, a slice, a cell, a point in time. */
export interface MarkInfo {
  /** Read out for the mark, and the label of its selection. */
  label: string;
  tip: TipContent;
  /** Where the tooltip points, in the chart's own coordinates. */
  x: number;
  y: number;
  /** Where the arrow keys find it. */
  row: number;
  column: number;
  filters: ClickedValue[] | null;
}

export interface MarksOptions {
  chartId: string;
  selected?: Selection | null | undefined;
  onSelect?: ((selection: Selection) => void) | undefined;
  /** For charts where the pointer only has to be near a mark. */
  nearest?: (x: number, y: number) => number | null;
}

/** Pointer, touch and keyboard for the marks of one chart, which together are one tab stop. */
export function useMarks(marks: MarkInfo[], { chartId, selected, onSelect, nearest }: MarksOptions) {
  const [active, setActive] = useState<number | null>(null);
  const [closed, setClosed] = useState(false);
  const [stop, setStop] = useState(0);
  // A first tap only shows the tooltip, or a phone could never read a value without filtering.
  const [tap, setTap] = useState<"mouse" | "first" | "again">("mouse");

  // Several marks can share a filter: grouped bars whose series can't be clicked.
  const chosen = new Set(
    marks.flatMap((mark, index) => (isSelected(selected, chartId, mark.filters) ? [index] : [])),
  );
  const current = active !== null && active < marks.length ? active : null;
  const tabStop = stop < marks.length ? stop : 0;
  const clickable = (index: number) => Boolean(onSelect && marks[index]?.filters);

  const show = (index: number | null) => {
    setActive(index);
    setClosed(false);
  };
  const select = (index: number) => {
    const mark = marks[index];
    if (mark?.filters) {
      onSelect?.({ chartId, label: mark.label, filters: mark.filters });
    }
  };
  const find = (event: MouseEvent<SVGSVGElement>): number | null => {
    if (nearest) {
      const box = event.currentTarget.getBoundingClientRect();
      return nearest(event.clientX - box.left, event.clientY - box.top);
    }
    return markOf(event.target);
  };

  const touched = tap !== "mouse" && active !== null;
  useEffect(() => {
    if (!touched) {
      return undefined;
    }
    const away = (event: Event) => {
      if (!(event.target instanceof Element && event.target.closest("[data-chart]"))) {
        setActive(null);
      }
    };
    document.addEventListener("pointerdown", away);
    return () => {
      document.removeEventListener("pointerdown", away);
    };
  }, [touched]);

  return {
    active: current,
    /** The mark whose tooltip is open. */
    open: current !== null && !closed ? marks[current] : undefined,
    /** Whether a mark steps back, because another one is pointed at or selected. */
    dimmed: (index: number) =>
      index !== current && !chosen.has(index) && (chosen.size > 0 || current !== null),
    chosen,
    mark: (index: number) => ({
      "data-mark": index,
      role: clickable(index) ? "button" : "img",
      tabIndex: index === tabStop ? 0 : -1,
      "aria-label": spoken(marks[index]),
      "aria-pressed": clickable(index) ? chosen.has(index) : undefined,
      className: cn("group/mark outline-none", clickable(index) && "cursor-pointer"),
    }),
    handlers: {
      onPointerMove: (event: PointerEvent<SVGSVGElement>) => {
        if (event.pointerType !== "touch") {
          show(find(event));
        }
      },
      onPointerLeave: (event: PointerEvent<SVGSVGElement>) => {
        if (event.pointerType !== "touch") {
          show(null);
        }
      },
      onPointerDown: (event: PointerEvent<SVGSVGElement>) => {
        if (event.pointerType === "touch") {
          const index = find(event);
          setTap(index !== null && index === current ? "again" : "first");
          show(index);
        } else {
          setTap("mouse");
        }
      },
      onClick: (event: MouseEvent<SVGSVGElement>) => {
        const index = find(event);
        if (index !== null && tap !== "first") {
          select(index);
        }
        setTap((old) => (old === "first" ? "again" : old));
      },
      onFocus: (event: FocusEvent<SVGSVGElement>) => {
        const index = markOf(event.target);
        if (index !== null) {
          setStop(index);
          show(index);
        }
      },
      onBlur: () => {
        show(null);
      },
      onKeyDown: (event: KeyboardEvent<SVGSVGElement>) => {
        const index = markOf(event.target);
        if (index === null) {
          return;
        }
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          select(index);
          return;
        }
        if (event.key === "Escape") {
          setClosed(true);
          return;
        }
        const next = step(marks, index, event.key);
        if (next !== null) {
          event.preventDefault();
          event.currentTarget.querySelector<SVGElement>(`[data-mark="${next}"]`)?.focus();
        }
      },
    },
  };
}

export type Marks = ReturnType<typeof useMarks>;

function markOf(target: EventTarget): number | null {
  const mark = target instanceof Element ? target.closest("[data-mark]") : null;
  return mark ? Number(mark.getAttribute("data-mark")) : null;
}

function spoken(mark: MarkInfo | undefined): string {
  if (!mark) {
    return "";
  }
  const rows = mark.tip.rows.map(({ name, value, note }) => {
    const figure = note ? `${value}, ${note}` : value;
    return name === "" || name === mark.tip.title ? figure : `${name} ${figure}`;
  });
  return `${mark.tip.title}: ${rows.join("; ")}`;
}

/** Where a key leads. In a chart with one row or one column, every arrow goes along it. */
export function step(marks: MarkInfo[], from: number, key: string): number | null {
  const here = marks[from];
  if (!here) {
    return null;
  }
  if (key === "Home" || key === "End") {
    return key === "Home" ? 0 : marks.length - 1;
  }
  const way = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[key];
  if (way === undefined) {
    return null;
  }
  const across = key === "ArrowRight" || key === "ArrowLeft";
  const flat =
    marks.every((mark) => mark.row === here.row) || marks.every((mark) => mark.column === here.column);
  if (flat) {
    const next = from + way;
    return next >= 0 && next < marks.length ? next : null;
  }
  let best: number | null = null;
  let distance = Infinity;
  marks.forEach((mark, index) => {
    const inLine = across ? mark.row === here.row : mark.column === here.column;
    const away = way * (across ? mark.column - here.column : mark.row - here.row);
    if (inLine && away > 0 && away < distance) {
      best = index;
      distance = away;
    }
  });
  return best;
}
