import { X } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { StepHeading } from "@/dashboards/builder/StepHeading";

// The API sends one reply at the end, so these follow the clock, in the order the work is done.
const STAGES = [
  { after: 0, text: "Reading your request and finding the tables…" },
  { after: 6_000, text: "Picking charts that fit…" },
  { after: 14_000, text: "Writing the queries and checking them…" },
  { after: 35_000, text: "Still on it. Bigger requests take up to a minute and a half." },
];

/** Shown while the plan is made. */
export function Waiting({ onCancel }: { onCancel: () => void }) {
  const [stage, setStage] = useState(0);
  useEffect(() => {
    const timers = STAGES.slice(1).map(({ after }, index) =>
      window.setTimeout(() => {
        setStage(index + 1);
      }, after),
    );
    return () => {
      timers.forEach((timer) => {
        window.clearTimeout(timer);
      });
    };
  }, []);
  return (
    <div className="flex flex-col gap-6">
      <StepHeading title="Planning your dashboard" mood="thinking" takeFocus>
        <p aria-live="polite">{STAGES[stage]?.text}</p>
      </StepHeading>
      <div aria-hidden className="cascade grid grid-cols-4 gap-3">
        {["h-14", "h-14", "h-14", "h-14", "col-span-4 h-28", "col-span-2 h-20", "col-span-2 h-20"].map(
          (shape, index) => (
            <div key={index} className={shape}>
              <div
                className="h-full animate-pulse rounded-xl border border-border bg-card/70"
                style={{ animationDelay: `${index * 180}ms` }}
              />
            </div>
          ),
        )}
      </div>
      <Button variant="secondary" className="self-start" onClick={onCancel}>
        <X aria-hidden />
        Cancel
      </Button>
    </div>
  );
}
