import { MySQL, PostgreSQL, type SQLDialect } from "@codemirror/lang-sql";
import { tagHighlighter, tags } from "@lezer/highlight";

/** Classes from index.css, so SQL has the same colours in the editor and in answers. */
export const sqlClasses = tagHighlighter([
  { tag: [tags.keyword, tags.operatorKeyword], class: "sql-keyword" },
  { tag: [tags.string, tags.special(tags.string)], class: "sql-string" },
  { tag: [tags.number, tags.bool, tags.null], class: "sql-number" },
  { tag: [tags.typeName, tags.standard(tags.name)], class: "sql-type" },
  { tag: [tags.lineComment, tags.blockComment], class: "sql-comment" },
]);

export function dialectOf(name: string): SQLDialect {
  return name.startsWith("mysql") ? MySQL : PostgreSQL;
}
