import { useState } from "react";

import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

const MAX_TITLE = 120;

/** Renames in place: Enter or leaving the field keeps the text, Escape doesn't. */
export function TitleForm({
  title,
  label,
  className,
  onDone,
}: {
  title: string;
  label: string;
  className?: string;
  /** The new title, or null when nothing changes. */
  onDone: (title: string | null) => void;
}) {
  const [text, setText] = useState(title);
  const keep = () => {
    const next = text.replace(/\s+/g, " ").trim();
    onDone(next === "" || next === title ? null : next);
  };
  return (
    <form
      className="min-w-0 flex-1"
      onSubmit={(event) => {
        event.preventDefault();
        keep();
      }}
    >
      <Input
        autoFocus
        aria-label={label}
        value={text}
        maxLength={MAX_TITLE}
        className={cn("h-8 px-2", className)}
        onFocus={(event) => {
          event.currentTarget.select();
        }}
        onChange={(event) => {
          setText(event.target.value);
        }}
        onBlur={keep}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.stopPropagation();
            onDone(null);
          }
        }}
      />
    </form>
  );
}
