import { ArrowLeft, ArrowRight, Sparkles } from "lucide-react";
import { type SyntheticEvent, useRef, useState } from "react";

import { useIsAdmin } from "@/auth/session";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toast";
import { useAddTerm } from "@/connections/knowledge";
import { answersOf, type Choice, suggestedChoice } from "@/dashboards/builder/choices";
import { PlanningError } from "@/dashboards/builder/PlanningError";
import { QuestionField } from "@/dashboards/builder/QuestionField";
import { StepHeading } from "@/dashboards/builder/StepHeading";
import { type BuildState, termsToSave } from "@/dashboards/builder/useBuild";
import type { Form } from "@/dashboards/types";

/** All questions on one screen, each with a suggested answer already picked. */
export function FormStep({ build, form }: { build: BuildState; form: Form }) {
  const admin = useIsAdmin();
  const notify = useToast();
  const addTerm = useAddTerm(build.asked?.connectionId ?? "");
  const box = useRef<HTMLFormElement>(null);
  const [checked, setChecked] = useState(false);
  const answers = answersOf(form.questions, build.choices);

  const saveTerms = async () => {
    for (const { term, definition } of admin ? termsToSave(build) : []) {
      try {
        await addTerm.mutateAsync({ term, definition });
        notify(`Saved “${term}” in the glossary`);
      } catch {
        notify(`“${term}” wasn't saved in the glossary`, { failed: true });
      }
    }
  };
  const submit = () => {
    const missing = answers.findIndex(({ answer }) => answer === "");
    if (missing !== -1) {
      setChecked(true);
      box.current?.querySelectorAll("fieldset")[missing]?.querySelector<HTMLElement>("input:not([type])")?.focus();
      return;
    }
    void saveTerms();
    // Off again, or coming back and pressing Continue would save the same terms twice.
    build.patch({ choices: build.choices.map((choice) => ({ ...choice, save: false })) });
    build.submitAnswers(answers);
  };
  const change = (at: number, choice: Choice) => {
    build.patch({
      choices: form.questions.map((question, index) =>
        index === at ? choice : (build.choices[index] ?? suggestedChoice(question)),
      ),
    });
  };
  return (
    <>
      <StepHeading title={form.questions.length === 1 ? "One quick question" : "A few quick questions"} takeFocus>
        <p>I picked what fits your tables. Change what you like.</p>
      </StepHeading>
      {build.error ? <PlanningError error={build.error} onRetry={submit} /> : null}
      <form
        ref={box}
        onSubmit={(event: SyntheticEvent<HTMLFormElement>) => {
          event.preventDefault();
          submit();
        }}
        className="flex flex-col gap-4"
      >
        <div className="cascade flex flex-col gap-4">
          {form.questions.map((question, index) => (
            <QuestionField
              key={index}
              number={index + 1}
              question={question}
              choice={build.choices[index] ?? suggestedChoice(question)}
              maySave={admin}
              missing={checked && answers[index]?.answer === ""}
              onChange={(choice) => {
                change(index, choice);
              }}
            />
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit">
            Continue
            <ArrowRight aria-hidden />
          </Button>
          <Button type="button" variant="secondary" onClick={build.takeSuggestions}>
            <Sparkles aria-hidden />
            Use the suggestions
          </Button>
          <Button type="button" variant="ghost" className="sm:ml-auto" onClick={build.back}>
            <ArrowLeft aria-hidden />
            Back
          </Button>
        </div>
      </form>
    </>
  );
}
