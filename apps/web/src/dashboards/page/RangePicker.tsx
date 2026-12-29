import * as Dialog from "@radix-ui/react-dialog";
import { CalendarDays, Check, ChevronDown } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { daysOf, PERIODS, rangeLabel } from "@/dashboards/period";
import type { DateRange } from "@/dashboards/types";

/** The dates of the whole dashboard: ready-made periods, and own dates at the bottom. */
export function RangePicker({
  range,
  onChange,
}: {
  range: DateRange;
  onChange: (range: DateRange) => void;
}) {
  const [open, setOpen] = useState(false);
  const choose = (next: DateRange) => {
    setOpen(false);
    onChange(next);
  };
  return (
    <div className="relative">
      <Dialog.Root modal={false} open={open} onOpenChange={setOpen}>
        <Dialog.Trigger asChild>
          <Button variant="secondary" size="sm" aria-label={`Dates: ${rangeLabel(range)}`}>
            <CalendarDays aria-hidden />
            {rangeLabel(range)}
            <ChevronDown aria-hidden className="opacity-60 print:hidden" />
          </Button>
        </Dialog.Trigger>
        <Dialog.Content
          aria-describedby={undefined}
          className="absolute top-full left-0 z-30 mt-1 w-72 max-w-[calc(100vw-2rem)] animate-enter rounded-xl border border-border bg-popover text-sm shadow-lg outline-none"
        >
          <Dialog.Title className="sr-only">Dates</Dialog.Title>
          <ul className="p-1">
            {PERIODS.map(({ preset, label }) => {
              const chosen = range.preset === preset;
              return (
                <li key={preset}>
                  <button
                    type="button"
                    aria-pressed={chosen}
                    className="flex w-full items-center justify-between rounded-md px-3 py-1.5 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
                    onClick={() => {
                      choose({ preset, start: null, end: null });
                    }}
                  >
                    {label}
                    {chosen ? <Check aria-hidden className="size-4 text-primary" /> : null}
                  </button>
                </li>
              );
            })}
          </ul>
          <OwnDates range={range} onChoose={choose} />
        </Dialog.Content>
      </Dialog.Root>
    </div>
  );
}

function OwnDates({ range, onChoose }: { range: DateRange; onChoose: (range: DateRange) => void }) {
  const days = daysOf(range);
  const [start, setStart] = useState(days?.start ?? "");
  const [end, setEnd] = useState(days?.end ?? "");
  const backwards = start !== "" && end !== "" && start > end;
  return (
    <form
      className="grid grid-cols-2 gap-2 border-t border-border p-3"
      onSubmit={(event) => {
        event.preventDefault();
        onChoose({ preset: "custom", start: start || null, end: end || null });
      }}
    >
      <label className="text-xs text-muted-foreground">
        From
        <Input
          type="date"
          value={start}
          className="mt-1 h-8 px-2 text-foreground"
          onChange={(event) => {
            setStart(event.target.value);
          }}
        />
      </label>
      <label className="text-xs text-muted-foreground">
        To
        <Input
          type="date"
          value={end}
          aria-invalid={backwards}
          className="mt-1 h-8 px-2 text-foreground"
          onChange={(event) => {
            setEnd(event.target.value);
          }}
        />
      </label>
      {backwards ? (
        <p role="alert" className="col-span-2 text-xs text-destructive">
          The first day is after the last.
        </p>
      ) : null}
      <Button
        type="submit"
        size="sm"
        variant="secondary"
        className="col-span-2"
        disabled={backwards || (start === "" && end === "")}
      >
        Use these dates
      </Button>
    </form>
  );
}
