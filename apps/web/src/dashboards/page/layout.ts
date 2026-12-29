/** Where a card lies in the grid, measured from the grid's top left corner. */
export interface Box {
  id: string;
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface Point {
  x: number;
  y: number;
}

/** Where a dragged card would land: next to card `beside`, and its place in the list. */
export interface Drop {
  beside: string;
  after: boolean;
  place: number;
}

function distance(box: Box, point: Point): number {
  const x = Math.max(box.left - point.x, 0, point.x - box.left - box.width);
  const y = Math.max(box.top - point.y, 0, point.y - box.top - box.height);
  return Math.hypot(x, y);
}

/** The place nearest to `point`, or null where dropping changes nothing. `boxes` are in list
 * order, as they lay when the drag began. `stacked` is the phone's single column. */
export function dropAt(boxes: Box[], dragged: string, point: Point, stacked: boolean): Drop | null {
  const nearest = boxes.reduce<Box | null>(
    (best, box) => (best && distance(best, point) <= distance(box, point) ? best : box),
    null,
  );
  if (!nearest || nearest.id === dragged) {
    return null;
  }
  const after = stacked
    ? point.y > nearest.top + nearest.height / 2
    : point.x > nearest.left + nearest.width / 2;
  const others = boxes.filter(({ id }) => id !== dragged);
  const place = others.findIndex(({ id }) => id === nearest.id) + (after ? 1 : 0);
  const from = boxes.findIndex(({ id }) => id === dragged);
  return place === from ? null : { beside: nearest.id, after, place };
}

/** How many columns or rows a length covers, when each is `track` long with `gap` between. */
export function tracksIn(length: number, track: number, gap: number): number {
  return Math.round((length + gap) / (track + gap));
}

/** How long that many columns or rows are. */
export function lengthOf(tracks: number, track: number, gap: number): number {
  return tracks * (track + gap) - gap;
}
