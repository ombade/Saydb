import { highlightCode } from "@lezer/highlight";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";
import { dialectOf, sqlClasses } from "@/sql/highlight";

/** SQL to read, coloured like the editor. */
export function SqlCode({
  sql,
  dialect = "postgres",
  className,
}: {
  sql: string;
  dialect?: string;
  className?: string;
}) {
  const parts: ReactNode[] = [];
  highlightCode(
    sql,
    dialectOf(dialect).language.parser.parse(sql),
    sqlClasses,
    (text, classes) => {
      parts.push(
        classes ? (
          <span key={parts.length} className={classes}>
            {text}
          </span>
        ) : (
          text
        ),
      );
    },
    () => {
      parts.push("\n");
    },
  );
  return (
    <pre className={cn("overflow-x-auto font-mono text-xs leading-relaxed", className)}>
      <code>{parts}</code>
    </pre>
  );
}
