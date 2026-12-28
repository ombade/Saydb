/** Render a value as text. Null shows as an em dash, so it isn't mistaken for "null". */
export function cellText(value: unknown): string {
  if (value === null || value === undefined) {
    return "—";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "bigint") {
    return value.toString();
  }
  return JSON.stringify(value);
}

const NUMBER = /^-?\d+(\.\d+)?$/;
const LOOKED_AT = 50;

/** Decimals arrive as text, so a column counts as numbers when its first values all look so. */
export function isNumeric(rows: unknown[][], column: number): boolean {
  const values = rows
    .slice(0, LOOKED_AT)
    .map((row) => row[column])
    .filter((value) => value !== null && value !== undefined);
  return (
    values.length > 0 &&
    values.every(
      (value) => typeof value === "number" || (typeof value === "string" && NUMBER.test(value)),
    )
  );
}

export interface Sort {
  column: number;
  descending: boolean;
}

/** A sorted copy; nulls go last either way. */
export function sortRows(rows: unknown[][], { column, descending }: Sort): unknown[][] {
  const numeric = isNumeric(rows, column);
  const direction = descending ? -1 : 1;
  return [...rows].sort((left, right) => {
    const [a, b] = [left[column], right[column]];
    if (a === null || a === undefined || b === null || b === undefined) {
      return Number(a === null || a === undefined) - Number(b === null || b === undefined);
    }
    return (
      direction *
      (numeric ? Number(a) - Number(b) : cellText(a).localeCompare(cellText(b), undefined, { numeric: true }))
    );
  });
}

/** CSV text. A text value a spreadsheet would run as a formula gets a leading apostrophe:
 * rows come from someone's database and may hold anything. */
export function toCsv(columns: string[], rows: unknown[][]): string {
  const field = (value: unknown) => {
    if (value === null || value === undefined) {
      return "";
    }
    let text = cellText(value);
    if (typeof value !== "number" && !NUMBER.test(text) && /^[=+\-@\t\r]/.test(text)) {
      text = `'${text}`;
    }
    return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  return [columns, ...rows].map((row) => row.map(field).join(",")).join("\r\n");
}

export function download(name: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}
