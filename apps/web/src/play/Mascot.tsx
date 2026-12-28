import { useEffect, useRef } from "react";

import { cn } from "@/lib/utils";
import { prefersStill } from "@/play/motion";

export type Mood = "idle" | "thinking" | "happy" | "puzzled";

const EYE_REACH = 3;

/** The dbsay character: a database with a face. Its eyes follow the mouse. Decoration only, so
 * it is hidden from screen readers and whatever it reacts to is also said in words. */
export function Mascot({ mood = "idle", className }: { mood?: Mood; className?: string }) {
  const figure = useRef<SVGSVGElement>(null);
  useEffect(() => {
    if (prefersStill()) {
      return;
    }
    // Written to CSS variables, so following the mouse never re-renders React.
    const look = (event: PointerEvent) => {
      const svg = figure.current;
      if (svg === null) {
        return;
      }
      const box = svg.getBoundingClientRect();
      const x = event.clientX - (box.left + box.width / 2);
      const y = event.clientY - (box.top + box.height / 2);
      const distance = Math.max(Math.hypot(x, y), 1);
      const reach = Math.min(distance / 40, 1) * EYE_REACH;
      svg.style.setProperty("--look-x", `${(x / distance) * reach}px`);
      svg.style.setProperty("--look-y", `${(y / distance) * reach}px`);
    };
    window.addEventListener("pointermove", look, { passive: true });
    return () => {
      window.removeEventListener("pointermove", look);
    };
  }, []);
  return (
    <svg
      ref={figure}
      viewBox="0 0 100 110"
      aria-hidden
      data-mood={mood}
      className={cn("mascot size-24 shrink-0 overflow-visible", className)}
    >
      <ellipse className="mascot-shadow" cx="50" cy="104" rx="26" ry="4" fill="black" opacity="0.18" />
      <g className="mascot-body">
        <path d="M16 24v56c0 9 15 16 34 16s34-7 34-16V24z" fill="var(--primary)" />
        <path
          d="M16 46c0 9 15 16 34 16s34-7 34-16M16 68c0 9 15 16 34 16s34-7 34-16"
          fill="none"
          stroke="var(--mascot-line)"
          strokeWidth="2.5"
          opacity="0.35"
        />
        <ellipse cx="50" cy="24" rx="34" ry="14" fill="var(--mascot-top)" />
        <rect x="24" y="42" width="52" height="32" rx="14" fill="var(--mascot-face)" />
        <g className="mascot-eyes" fill="white">
          {mood === "happy" ? (
            <path
              d="M35 57q4.500-6 9 0M56 57q4.500-6 9 0"
              fill="none"
              stroke="white"
              strokeWidth="3"
              strokeLinecap="round"
            />
          ) : (
            <>
              <ellipse cx="39.500" cy="55" rx="4" ry="5" />
              <ellipse cx="60.500" cy="55" rx="4" ry={mood === "puzzled" ? 3 : 5} />
            </>
          )}
        </g>
        <path
          d={MOUTHS[mood]}
          fill="none"
          stroke="white"
          strokeWidth="2.5"
          strokeLinecap="round"
        />
        <circle cx="31" cy="64" r="3" fill="var(--fun-pink)" opacity="0.8" />
        <circle cx="69" cy="64" r="3" fill="var(--fun-pink)" opacity="0.8" />
      </g>
    </svg>
  );
}

const MOUTHS: Record<Mood, string> = {
  idle: "M45 65q5 4 10 0",
  thinking: "M47 66h6",
  happy: "M43 63q7 8 14 0",
  puzzled: "M45 67q3-4 5-1t5-1",
};
