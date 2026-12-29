import { useEffect, useRef, useState } from "react";

import {
  answersOf,
  type Choice,
  definitionOf,
  suggestedChoice,
} from "@/dashboards/builder/choices";
import { usePlanDashboard } from "@/dashboards/queries";
import type { DashboardPlan, Form, FormAnswer } from "@/dashboards/types";

export const MAX_REQUEST = 2_000;
const WISH = "\nAlso add this chart: ";

export type Step = "request" | "form" | "plan";

interface Build {
  step: Step;
  /** False until the first change of step, so opening the page doesn't move the focus. */
  moved: boolean;
  request: string;
  connectionId: string | null;
  /** The request and database that `form` and `plan` were made for. */
  asked: { request: string; connectionId: string } | null;
  form: Form | null;
  choices: Choice[];
  plan: DashboardPlan | null;
  /** The answers `plan` was made with. */
  answers: FormAnswer[];
  /** Charts asked for on top of the request, and the one being typed. */
  wishes: string[];
  wish: string;
  title: string | null;
  period: DashboardPlan["period"] | null;
  unticked: string[];
}

const NOTHING_PLANNED = {
  form: null,
  choices: [],
  plan: null,
  answers: [],
  wishes: [],
  wish: "",
  title: null,
  period: null,
  unticked: [],
} satisfies Partial<Build>;

const START: Build = {
  step: "request",
  moved: false,
  request: "",
  connectionId: null,
  asked: null,
  ...NOTHING_PLANNED,
};

function fullRequest(request: string, wishes: string[]): string {
  return [request, ...wishes].join(WISH);
}

/** Everything typed and picked on the way from a request to a plan. It outlives the steps, so
 * going back, cancelling or an error loses nothing. */
export function useBuild() {
  const [build, setBuild] = useState(START);
  const planning = usePlanDashboard();
  const aborter = useRef<AbortController | null>(null);
  useEffect(() => () => aborter.current?.abort(), []);

  const patch = (changes: Partial<Build>) => {
    setBuild((current) => ({ ...current, ...changes }));
  };
  const go = (step: Step) => {
    planning.reset();
    patch({ step, moved: true });
  };

  const send = (
    asked: { request: string; connectionId: string },
    { answers, wishes }: { answers: FormAnswer[]; wishes: string[] },
  ) => {
    const controller = new AbortController();
    aborter.current = controller;
    patch({ moved: true });
    planning.mutate(
      {
        connectionId: asked.connectionId,
        request: fullRequest(asked.request, wishes),
        answers,
        skipQuestions: wishes.length > 0,
        signal: controller.signal,
      },
      {
        onSuccess: ({ form, plan }) => {
          if (form) {
            patch({ step: "form", form, choices: form.questions.map(suggestedChoice) });
          } else if (plan) {
            patch({ step: "plan", plan, answers, wishes, wish: "" });
          }
        },
      },
    );
  };

  /** The first step. The same request again shows what was made for it, which costs nothing. */
  const submitRequest = (connectionId: string) => {
    const request = build.request.trim();
    const same = build.asked?.request === request && build.asked.connectionId === connectionId;
    if (same && (build.form ?? build.plan)) {
      go(build.form ? "form" : "plan");
      return;
    }
    const asked = { request, connectionId };
    patch({ ...NOTHING_PLANNED, asked });
    send(asked, { answers: [], wishes: [] });
  };

  const submitAnswers = (answers: FormAnswer[]) => {
    if (build.plan && JSON.stringify(answers) === JSON.stringify(build.answers)) {
      go("plan");
    } else if (build.asked) {
      send(build.asked, { answers, wishes: build.wishes });
    }
  };

  const planned = fullRequest(build.asked?.request ?? "", build.wishes);
  return {
    ...build,
    patch,
    waiting: planning.isPending,
    error: planning.error,
    /** What the dashboard was made from, as stored with it. */
    planned,
    wishRoom: Math.max(0, MAX_REQUEST - planned.length - WISH.length),
    submitRequest,
    submitAnswers,
    takeSuggestions: () => {
      const questions = build.form?.questions ?? [];
      const choices = questions.map(suggestedChoice);
      patch({ choices });
      submitAnswers(answersOf(questions, choices));
    },
    addChart: () => {
      const wish = build.wish.trim();
      if (build.asked && wish !== "") {
        send(build.asked, { answers: build.answers, wishes: [...build.wishes, wish] });
      } else {
        planning.reset(); // "Try again" after the text was cleared: the error goes too
      }
    },
    back: () => {
      go(build.step === "plan" && build.form ? "form" : "request");
    },
    cancel: () => {
      aborter.current?.abort();
      planning.reset();
    },
  };
}

export type BuildState = ReturnType<typeof useBuild>;

/** The terms an admin ticked, with what their answers say. */
export function termsToSave({ form, choices }: Pick<BuildState, "form" | "choices">) {
  const questions = form?.questions ?? [];
  return answersOf(questions, choices).flatMap((answer, index) => {
    const term = questions[index]?.term;
    return term && choices[index]?.save ? [{ term, definition: definitionOf(answer) }] : [];
  });
}
