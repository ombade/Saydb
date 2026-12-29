import type { Form, FormAnswer } from "@/dashboards/types";

export type FormQuestion = Form["questions"][number];

/** What is picked for one question: one of its options, or the typed text. */
export interface Choice {
  picked: number | "other";
  text: string;
  /** Save the answer as the meaning of the question's `term`. */
  save: boolean;
}

export function suggestedChoice(question: FormQuestion): Choice {
  return { picked: Math.max(0, question.options.indexOf(question.suggested)), text: "", save: false };
}

/** The answer in words; empty while "Something else" has no text. */
export function answerTo(question: FormQuestion, choice: Choice): string {
  return choice.picked === "other" ? choice.text.trim() : (question.options[choice.picked] ?? "");
}

export function answersOf(questions: FormQuestion[], choices: Choice[]): FormAnswer[] {
  return questions.map((question, index) => ({
    question: question.question,
    answer: answerTo(question, choices[index] ?? suggestedChoice(question)),
  }));
}

/** An answer such as "Payment date" says little by itself, so the question goes with it. */
export function definitionOf({ question, answer }: FormAnswer): string {
  return `${question} ${answer}`;
}
