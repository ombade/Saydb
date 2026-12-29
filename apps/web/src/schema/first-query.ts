import type { Table } from "@/connections/knowledge";

const PLAIN = /^[a-z_][a-z0-9_]*$/;
const MAX_COLUMNS = 12;

/** A query to start from in the editor: some rows of the table, without its personal data. */
export function firstQuery(table: Table, dialect: string): string {
  const name = table.ref.split(".").at(-1) ?? table.ref;
  if (dialect === "mongodb") {
    return JSON.stringify({ collection: name, pipeline: [{ $limit: 100 }] }, null, 2);
  }
  const mark = dialect === "mysql" ? "`" : '"';
  const quoted = (part: string) =>
    PLAIN.test(part) ? part : `${mark}${part.replaceAll(mark, mark + mark)}${mark}`;
  const open = table.columns.filter(({ pii }) => pii === "none").map((column) => quoted(column.name));
  const columns = open.length > 0 ? open.slice(0, MAX_COLUMNS) : ["count(*)"];
  return `select ${columns.join(", ")}\nfrom ${table.ref.split(".").map(quoted).join(".")}\nlimit 100`;
}
