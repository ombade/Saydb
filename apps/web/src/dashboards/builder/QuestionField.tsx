import { Sparkles } from "lucide-react";
import { type ReactNode, useId } from "react";

import { Input } from "@/components/ui/input";
import {
  answerTo,
  type Choice,
  definitionOf,
  type FormQuestion,
} from "@/dashboards/builder/choices";

const MAX_ANSWER = 500;

/** One question of the form: options to click, or an answer in one's own words. */
export function QuestionField({
  question,
  number,
  choice,
  maySave,
  missing,
  onChange,
}: {
  question: FormQuestion;
  number: number;
  choice: Choice;
  /** Whether the answer can go to the glossary: admins only. */
  maySave: boolean;
  /** "Something else" is picked but nothing was typed, and Continue was pressed. */
  missing: boolean;
  onChange: (choice: Choice) => void;
}) {
  const name = useId();
  const other = choice.picked === "other";
  const answer = answerTo(question, choice);
  return (
    <fieldset className="min-w-0 rounded-xl border border-border bg-card p-4 transition-colors duration-150 focus-within:border-border-strong md:p-5">
      <legend className="sr-only">{question.question}</legend>
      <p aria-hidden className="flex gap-3 font-medium">
        <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs text-primary">
          {number}
        </span>
        {question.question}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        {question.options.map((option, index) => (
          <Option
            key={index}
            name={name}
            checked={choice.picked === index}
            onPick={() => {
              onChange({ ...choice, picked: index });
            }}
          >
            {option}
            {option === question.suggested ? (
              <span className="flex items-center gap-1 text-xs text-primary">
                <Sparkles aria-hidden className="size-3" />
                Suggested
              </span>
            ) : null}
          </Option>
        ))}
        <Option
          name={name}
          checked={other}
          onPick={() => {
            onChange({ ...choice, picked: "other" });
          }}
        >
          Something else
        </Option>
      </div>
      {other ? (
        <div className="mt-3 animate-enter">
          <Input
            aria-label={`Your answer: ${question.question}`}
            aria-invalid={missing || undefined}
            aria-describedby={missing ? `${name}-missing` : undefined}
            data-missing={missing || undefined}
            placeholder="Your answer"
            value={choice.text}
            maxLength={MAX_ANSWER}
            onChange={(event) => {
              onChange({ ...choice, text: event.target.value });
            }}
          />
          {missing ? (
            <p id={`${name}-missing`} className="mt-1 text-sm text-destructive">
              Type an answer, or pick one above.
            </p>
          ) : null}
        </div>
      ) : null}
      {question.term && maySave ? (
        <div className="mt-3 text-sm">
          <label className="flex w-fit cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={choice.save}
              onChange={(event) => {
                onChange({ ...choice, save: event.target.checked });
              }}
            />
            Save as what “{question.term}” means in the glossary
          </label>
          {choice.save && answer ? (
            <p className="mt-1 animate-enter pl-6 text-xs text-muted-foreground">
              Saved as: {definitionOf({ question: question.question, answer })}
            </p>
          ) : null}
        </div>
      ) : null}
    </fieldset>
  );
}

/** A real radio button that looks like a chip. */
function Option({
  name,
  checked,
  onPick,
  children,
}: {
  name: string;
  checked: boolean;
  onPick: () => void;
  children: ReactNode;
}) {
  return (
    <label className="relative flex min-h-10 cursor-pointer items-center gap-2 rounded-xl border border-border bg-background px-3 py-2 text-sm transition duration-150 hover:-translate-y-0.5 hover:border-border-strong active:scale-[0.98] has-checked:border-primary has-checked:bg-primary/10 has-focus-visible:ring-2 has-focus-visible:ring-ring">
      <input type="radio" name={name} checked={checked} onChange={onPick} className="peer sr-only" />
      <span
        aria-hidden
        className="flex size-4 shrink-0 items-center justify-center rounded-full border border-border-strong transition-colors after:size-2 after:scale-0 after:rounded-full after:bg-primary after:transition-transform peer-checked:border-primary peer-checked:after:scale-100"
      />
      {children}
    </label>
  );
}
