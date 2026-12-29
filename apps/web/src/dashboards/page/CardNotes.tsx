import { FilterX, TriangleAlert } from "lucide-react";

import { notesFor } from "@/dashboards/page/labels";
import type { ChartData, ClickedValue } from "@/dashboards/types";

/** What makes this chart's figures differ from the ones next to it. */
export function CardNotes({ data, filters }: { data: ChartData; filters: ClickedValue[] }) {
  const notes = notesFor(data, filters);
  const warnings = data.warnings.filter(({ blocking }) => blocking);
  if (notes.length === 0 && warnings.length === 0) {
    return null;
  }
  return (
    <ul className="flex max-h-16 shrink-0 flex-wrap gap-1 overflow-y-auto text-xs">
      {notes.map((note) => (
        <li
          key={note}
          className="flex items-center gap-1 rounded-md border border-warning/40 bg-warning/10 px-1.5 py-0.5 font-medium text-warning"
        >
          <FilterX aria-hidden className="size-3 shrink-0" />
          {note}
        </li>
      ))}
      {warnings.map(({ message }) => (
        <li
          key={message}
          className="flex items-start gap-1 rounded-md border border-warning/40 bg-warning/10 px-1.5 py-0.5"
        >
          <TriangleAlert aria-hidden className="mt-0.5 size-3 shrink-0 text-warning" />
          {message}
        </li>
      ))}
    </ul>
  );
}
