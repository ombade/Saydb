import { type ReactNode, useState } from "react";

import { FONT } from "@/charts/text";
import { Tip } from "@/charts/Tip";
import type { Marks } from "@/charts/useMarks";

/** The drawing of a chart with its tooltip. `data-chart` is how the page finds it for a PNG. */
export function Stage({
  marks,
  width,
  height,
  children,
}: {
  marks: Marks;
  width: number;
  height: number;
  children: ReactNode;
}) {
  const [svg, setSvg] = useState<SVGSVGElement | null>(null);
  return (
    <>
      <svg
        ref={setSvg}
        data-chart=""
        role="group"
        aria-label="Values. The arrow keys go from one to the next."
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        fontSize={FONT}
        // Series keep their colours in a high contrast theme: they tell the lines apart. Text
        // and lines get the system's colours from the variables ChartView sets.
        className="block max-w-full touch-manipulation overflow-visible forced-color-adjust-none select-none"
        {...marks.handlers}
      >
        {children}
      </svg>
      {marks.open && svg ? <Tip mark={marks.open} chart={svg} /> : null}
    </>
  );
}
