import { FormStep } from "@/dashboards/builder/FormStep";
import { PlanStep } from "@/dashboards/builder/PlanStep";
import { RequestStep } from "@/dashboards/builder/RequestStep";
import { StepTrail } from "@/dashboards/builder/StepTrail";
import type { BuildState } from "@/dashboards/builder/useBuild";
import { Waiting } from "@/dashboards/builder/Waiting";

/** The way from a request to a dashboard: describe it, answer what is unclear, check the plan. */
export function BuildPanel({ build }: { build: BuildState }) {
  return (
    <div className="glow flex flex-col gap-6 rounded-2xl border border-border p-4 sm:p-6 md:p-10">
      {/* Always there, because a live region added together with its text may not be read out. */}
      <p role="status" className="sr-only">
        {announcement(build)}
      </p>
      {build.moved ? <StepTrail current={build.step} /> : null}
      <CurrentStep build={build} />
    </div>
  );
}

function CurrentStep({ build }: { build: BuildState }) {
  if (build.waiting) {
    return <Waiting onCancel={build.cancel} />;
  }
  if (build.step === "form" && build.form) {
    return <FormStep build={build} form={build.form} />;
  }
  if (build.step === "plan" && build.plan) {
    return <PlanStep build={build} plan={build.plan} />;
  }
  return <RequestStep build={build} />;
}

function announcement({ waiting, step, form, plan, moved }: BuildState): string {
  if (waiting || !moved) {
    return "";
  }
  if (step === "form") {
    const count = form?.questions.length ?? 0;
    return `Step 2 of 3: ${count} ${count === 1 ? "question" : "questions"} to answer`;
  }
  if (step === "plan") {
    const count = plan?.charts.length ?? 0;
    return `Step 3 of 3: the plan has ${count} ${count === 1 ? "chart" : "charts"}`;
  }
  return "Step 1 of 3: describe the dashboard";
}
