/** The size of every label in a chart. */
export const FONT = 12;

/** About how wide text is in Inter. Labels are placed before they are drawn, and a guess on the
 * wide side keeps them apart without measuring each one in the page. */
export function textWidth(text: string, size = FONT): number {
  let width = 0;
  for (const character of text) {
    if (/[\u1100-\uffdc]|[\u{1f000}-\u{3ffff}]/u.test(character)) {
      width += 1.05;
    } else if (/[mwMW@%]/.test(character)) {
      width += 0.9;
    } else if (/[A-Z0-9]/.test(character)) {
      width += 0.7;
    } else if (/[iljtfr.,:;'|!()[\] ]/.test(character)) {
      width += 0.34;
    } else {
      width += 0.59;
    }
  }
  return width * size;
}

export function shorten(text: string, width: number, size = FONT): string {
  if (textWidth(text, size) <= width) {
    return text;
  }
  const characters = Array.from(text);
  while (characters.length > 1 && textWidth(`${characters.join("")}…`, size) > width) {
    characters.pop();
  }
  return `${characters.join("").trimEnd()}…`;
}
