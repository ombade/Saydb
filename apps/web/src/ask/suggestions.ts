import type { Table } from "@/connections/knowledge";

/** Answered from the stored schema, so it works on every database. */
export const OVERVIEW_QUESTION = "Give me an overview of this database";

/** Simple first questions about the biggest tables. They need no model call, and the answers
 * are easy to check. */
export function suggestQuestions(tables: Table[]): string[] {
  const biggest = tables
    .filter((table) => table.kind === "table")
    .sort((a, b) => (b.row_estimate ?? 0) - (a.row_estimate ?? 0))
    .map((table) => words(table.ref));
  const [first, second, third] = biggest;
  return [
    first ? `How many rows are in ${first}?` : null,
    second ? `Show me 10 rows from ${second}` : null,
    third ? `How many rows are in ${third}?` : null,
    first ? `Show me 10 rows from ${first}` : null,
  ].filter((question) => question !== null);
}

function words(ref: string): string {
  return (ref.split(".").at(-1) ?? ref).replaceAll("_", " ");
}
