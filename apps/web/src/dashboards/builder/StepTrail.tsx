import { Check } from "lucide-react";

import type { Step } from "@/dashboards/builder/useBuild";
import { cn } from "@/lib/utils";

const STEPS: { step: Step; label: string }[] = [
  { step: "request", label: "Describe" },
  { step: "form", label: "Answer" },
  { step: "plan", label: "Check" },
];

/** Where someone is on the way to a dashboard. */
export function StepTrail({ current }: { current: Step }) {
  const at = STEPS.findIndex(({ step }) => step === current);
  return (
    <ol aria-label="Steps" className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {STEPS.map(({ step, label }, index) => (
        <li
          key={step}
          aria-current={index === at ? "step" : undefined}
          className={cn("flex items-center gap-1.5", index === at && "font-medium text-foreground")}
        >
          <span
            aria-hidden
            className={cn(
              "flex size-5 items-center justify-center rounded-full border transition-colors",
              index === at && "border-primary bg-primary text-primary-foreground",
              index < at && "border-success/50 bg-success/10 text-success",
              index > at && "border-border",
            )}
          >
            {index < at ? <Check className="size-3" /> : index + 1}
          </span>
          {label}
        </li>
      ))}
    </ol>
  );
}
