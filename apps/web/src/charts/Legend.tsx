import { FONT, shorten, textWidth } from "@/charts/text";

export interface Key {
  name: string;
  colour: string;
}

const ROW = 18;
const SWATCH = 16;
const SPACE = 14;

interface Placed extends Key {
  x: number;
  y: number;
  text: string;
}

/** Names in reading order, wrapped; when that takes too many rows, cut short in a grid. */
export function legendLayout(keys: Key[], width: number): { placed: Placed[]; height: number } {
  // Two rows, or three in a narrow card, where two would leave three letters of each name.
  const most = width < 420 ? 3 : 2;
  const widest = Math.min(180, width - SWATCH);
  let [x, y] = [0, 0];
  const placed = keys.map((key) => {
    const text = shorten(key.name, widest);
    const size = SWATCH + textWidth(text) + SPACE;
    if (x > 0 && x + size - SPACE > width) {
      [x, y] = [0, y + ROW];
    }
    const at = { ...key, text, x, y };
    x += size;
    return at;
  });
  if (y < most * ROW) {
    return { placed, height: y + ROW + 6 };
  }
  const columns = Math.ceil(keys.length / most);
  const cell = width / columns;
  return {
    placed: keys.map((key, index) => ({
      ...key,
      text: shorten(key.name, cell - SWATCH - 6),
      x: (index % columns) * cell,
      y: Math.floor(index / columns) * ROW,
    })),
    height: Math.ceil(keys.length / columns) * ROW + 6,
  };
}

export function Legend({
  placed,
  mark = "box",
}: {
  placed: Placed[];
  mark?: "box" | "line" | "point";
}) {
  return (
    <g>
      {placed.map((key, index) => (
        <g key={index} transform={`translate(${key.x} ${key.y})`}>
          {mark === "point" ? (
            <path d={pointShape(index, 5, 8, 4.5)} fill={key.colour} />
          ) : mark === "line" ? (
            <rect y={7} width={11} height={2.5} rx={1} fill={key.colour} />
          ) : (
            <rect y={3} width={10} height={10} rx={2.5} fill={key.colour} />
          )}
          <text x={SWATCH} y={12} fontSize={FONT} className="fill-muted-foreground">
            {key.text}
          </text>
        </g>
      ))}
    </g>
  );
}

/** A circle, a square or a triangle, so points of different series differ in more than colour. */
export function pointShape(series: number, x: number, y: number, radius: number): string {
  if (series === 1) {
    const side = radius * 0.9;
    return `M${x - side} ${y - side}h${2 * side}v${2 * side}h${-2 * side}z`;
  }
  if (series === 2) {
    const side = radius * 1.2;
    return `M${x} ${y - side}L${x + side} ${y + side * 0.8}H${x - side}z`;
  }
  return `M${x - radius} ${y}a${radius} ${radius} 0 1 0 ${2 * radius} 0a${radius} ${radius} 0 1 0 ${-2 * radius} 0z`;
}
