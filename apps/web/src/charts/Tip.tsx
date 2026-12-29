import { useCallback } from "react";
import { createPortal } from "react-dom";

import type { MarkInfo } from "@/charts/useMarks";

const GAP = 12;
const EDGE = 8;

/** The tooltip of a mark. It lives at the end of the page, so a card that hides its overflow can't cut it,
 * and it is moved to stay inside the window. */
export function Tip({ mark, chart }: { mark: MarkInfo; chart: SVGSVGElement }) {
  const { x, y, tip } = mark;
  const place = useCallback(
    (element: HTMLDivElement | null) => {
      if (!element) {
        return undefined;
      }
      const move = () => {
        const box = chart.getBoundingClientRect();
        const [width, height] = [element.offsetWidth, element.offsetHeight];
        const at = { x: box.left + x, y: box.top + y };
        const left = Math.min(at.x - width / 2, window.innerWidth - width - EDGE);
        const above = at.y - height - GAP;
        const top = above >= EDGE ? above : Math.min(at.y + GAP, window.innerHeight - height - EDGE);
        element.style.left = `${Math.max(EDGE, left)}px`;
        element.style.top = `${Math.max(EDGE, top)}px`;
      };
      move();
      window.addEventListener("scroll", move, { capture: true, passive: true });
      window.addEventListener("resize", move);
      return () => {
        window.removeEventListener("scroll", move, { capture: true });
        window.removeEventListener("resize", move);
      };
    },
    [chart, x, y],
  );
  return createPortal(
    <div
      ref={place}
      role="tooltip"
      className="pointer-events-none fixed z-50 max-w-80 rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs text-foreground shadow-md print:hidden"
    >
      <p className="line-clamp-3 break-words text-muted-foreground">{tip.title}</p>
      <ul>
        {tip.rows.map((row, index) => (
          <li key={index} className="mt-0.5 flex flex-wrap items-center gap-x-1.5">
            {row.colour ? (
              <span
                aria-hidden
                className="h-0.5 w-3 shrink-0 rounded-full forced-color-adjust-none"
                style={{ background: row.colour }}
              />
            ) : null}
            <span className="font-semibold whitespace-nowrap tabular-nums">{row.value}</span>
            {row.name ? <span className="min-w-0 truncate text-muted-foreground">{row.name}</span> : null}
            {row.note ? <span className="whitespace-nowrap text-muted-foreground">{row.note}</span> : null}
          </li>
        ))}
      </ul>
    </div>,
    // In full screen only what is inside the full screen element shows.
    document.fullscreenElement?.contains(chart) ? document.fullscreenElement : document.body,
  );
}
