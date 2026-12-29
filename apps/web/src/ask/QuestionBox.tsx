import { ArrowUp, Square } from "lucide-react";
import { type ReactNode, type SyntheticEvent, useState } from "react";

import { IconButton } from "@/components/ui/icon-button";

const MAX_LENGTH = 2_000;

/** The box questions are typed in. Enter asks, Shift+Enter starts a new line. */
export function QuestionBox({
  placeholder,
  initial = "",
  onAsk,
  onStop,
  children,
}: {
  placeholder: string;
  /** Text to start with. The box then takes the focus. */
  initial?: string;
  onAsk: (question: string) => void;
  /** Given while a question is running: Ask becomes Stop. */
  onStop?: () => void;
  children?: ReactNode;
}) {
  const [question, setQuestion] = useState(initial);
  const send = () => {
    if (question.trim() !== "" && onStop === undefined) {
      onAsk(question.trim());
      setQuestion("");
    }
  };
  return (
    <form
      onSubmit={(event: SyntheticEvent<HTMLFormElement>) => {
        event.preventDefault();
        send();
      }}
      className="flex flex-col gap-1 rounded-2xl border border-input bg-card p-2 shadow-lg shadow-black/5 transition duration-150 focus-within:border-primary focus-within:ring-4 focus-within:ring-primary/15 hover:border-border-strong"
    >
      <label htmlFor="question" className="sr-only">
        Question
      </label>
      <textarea
        id="question"
        value={question}
        autoFocus={initial !== ""}
        rows={1}
        maxLength={MAX_LENGTH}
        placeholder={placeholder}
        onChange={(event) => {
          setQuestion(event.target.value);
        }}
        onKeyDown={(event) => {
          // While an input method is composing a character, Enter picks it.
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            send();
          }
        }}
        className="field-sizing-content max-h-48 min-h-11 w-full resize-none bg-transparent px-3 py-2.5 text-base focus-visible:ring-0"
      />
      <div className="flex items-center gap-2 pl-1">
        {children}
        <div className="ml-auto">
          {onStop ? (
            <IconButton label="Stop" variant="secondary" onClick={onStop}>
              <Square />
            </IconButton>
          ) : (
            <IconButton label="Ask" type="submit" variant="default" disabled={question.trim() === ""}>
              <ArrowUp />
            </IconButton>
          )}
        </div>
      </div>
    </form>
  );
}
