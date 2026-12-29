import { ChartNoAxesColumn } from "lucide-react";

export function EmptyChart() {
  return (
    <div className="flex h-full min-h-20 flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
      <ChartNoAxesColumn aria-hidden className="size-6 opacity-60" />
      <p>No data for this period</p>
    </div>
  );
}
