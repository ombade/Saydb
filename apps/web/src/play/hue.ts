// Spread out enough to tell apart, and none is the red that means danger.
const HUES = [230, 295, 340, 75, 160, 195];

/** The same name always gets the same colour. */
export function hueFor(name: string): number {
  let hash = 0;
  for (const character of name) {
    hash = (hash * 31 + character.charCodeAt(0)) % 9_973;
  }
  return HUES[hash % HUES.length] ?? 230;
}
