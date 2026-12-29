import { Check } from "lucide-react";
import { useState } from "react";

import { EXAMPLES } from "@/home/examples";
import { cn } from "@/lib/utils";
import { SqlCode } from "@/sql/SqlCode";

/** Recorded questions to click through: the tables, the SQL, the rows. */
export function WorkedExample() {
  const [picked, setPicked] = useState(0);
  const example = EXAMPLES[picked];
  if (!example) {
    return null;
  }
  return (
    <section
      aria-label="Example"
      className="flex min-w-0 flex-col gap-4 rounded-2xl border border-border bg-card p-4 text-sm shadow-xl shadow-black/10 sm:p-5"
    >
      <div role="group" aria-label="Pick a question" className="flex flex-col gap-1.5">
        {EXAMPLES.map(({ question }, index) => (
          <button
            key={question}
            type="button"
            aria-pressed={index === picked}
            onClick={() => {
              setPicked(index);
            }}
            className={cn(
              "rounded-xl border px-3 py-2 text-left outline-none transition duration-150 focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.99]",
              index === picked
                ? "border-primary bg-primary/10 font-medium"
                : "border-border text-muted-foreground hover:border-border-strong hover:text-foreground",
            )}
          >
            {question}
          </button>
        ))}
      </div>
      <div key={picked} aria-live="polite" className="cascade flex min-w-0 flex-col gap-3">
        <p className="flex gap-1.5 text-xs text-muted-foreground">
          <Check aria-hidden className="mt-0.5 size-3 shrink-0 text-success" />
          Tables: {example.tables.join(", ")}
        </p>
        <SqlCode sql={example.sql} className="rounded-lg border border-border bg-muted/50 p-3" />
        <table className="w-full text-left">
          <thead className="text-xs text-muted-foreground">
            <tr>
              {example.columns.map((column, index) => (
                <th key={column} scope="col" className={cn("py-1 font-medium", index > 0 && "text-right")}>
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {example.rows.map((row) => (
              <tr key={row[0]} className="border-t border-border">
                {row.map((value, index) => (
                  <td key={index} className={cn("py-1", index > 0 && "text-right tabular-nums")}>
                    {value}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">Recorded on the Pagila sample database.</p>
    </section>
  );
}
