import type { Relationship, Table } from "@/connections/knowledge";

export const BOX = { width: 176, height: 48 };
/** More boxes than this are unreadable, so the diagram opens on one table and its links. */
export const MAX_BOXES = 60;
const GAP = 44;
const ROUNDS = 400;
/** How far apart two linked boxes want to be, before stretching. */
const IDEAL = 105;
const STRETCH = 2.1;
/** Towards the middle, or groups without a link between them would drift apart. */
const PULL = 0.35;

export interface Point {
  x: number;
  y: number;
}

/** Links that count: an inferred one an admin removed doesn't, nor one to a table not shown. */
export function linksBetween(tables: Table[], relationships: Relationship[]): Relationship[] {
  const shown = new Set(tables.map(({ ref }) => ref));
  return relationships.filter(
    ({ source, target, confirmed }) => confirmed !== false && shown.has(source) && shown.has(target),
  );
}

/** The table and those it links to, directly. */
export function neighbours(ref: string, links: Relationship[]): Set<string> {
  const found = new Set([ref]);
  for (const { source, target } of links) {
    if (source === ref) {
      found.add(target);
    }
    if (target === ref) {
      found.add(source);
    }
  }
  return found;
}

/** The table with the most links, to open a large database on. */
export function busiest(tables: Table[], links: Relationship[]): string | null {
  const counts = new Map<string, number>();
  for (const { source, target } of links) {
    counts.set(source, (counts.get(source) ?? 0) + 1);
    counts.set(target, (counts.get(target) ?? 0) + 1);
  }
  const [first] = [...tables].sort(
    (left, right) => (counts.get(right.ref) ?? 0) - (counts.get(left.ref) ?? 0),
  );
  return first?.ref ?? null;
}

/** Where each box goes: linked tables pull each other in, all others push apart. The same schema
 * always gives the same picture, because nothing here is random. */
export function arrange(refs: string[], links: Relationship[]): Map<string, Point> {
  const linked = new Set(links.flatMap(({ source, target }) => [source, target]));
  const placed = spread(refs.filter((ref) => linked.has(ref)), links);
  const box = boundsOf([...placed.values()]);
  // Tables without a link would drift away, so they stand in rows below the others.
  const alone = refs.filter((ref) => !linked.has(ref));
  const perRow = Math.max(4, Math.floor((box.width + GAP) / (BOX.width + GAP)));
  alone.forEach((ref, index) => {
    placed.set(ref, {
      x: box.x + BOX.width / 2 + (index % perRow) * (BOX.width + GAP),
      y: box.y + box.height + GAP + BOX.height / 2 + Math.floor(index / perRow) * (BOX.height + GAP),
    });
  });
  return placed;
}

/** Fruchterman and Reingold's layout, in circles, then stretched: boxes are wide, and so is the
 * space they are drawn in. */
function spread(refs: string[], links: Relationship[]): Map<string, Point> {
  const points = refs.map((_, index) => {
    const angle = index * 2.399963; // the golden angle, so neighbours in the list start apart
    const distance = IDEAL * Math.sqrt(index + 0.5);
    return { x: Math.cos(angle) * distance, y: Math.sin(angle) * distance };
  });
  const at = new Map(refs.map((ref, index) => [ref, index]));
  const pairs = new Map<string, [number, number]>();
  for (const { source, target } of links) {
    const [from, to] = [at.get(source), at.get(target)];
    if (from !== undefined && to !== undefined && from !== to) {
      pairs.set(`${Math.min(from, to)}-${Math.max(from, to)}`, [from, to]);
    }
  }
  for (let round = 0; round < ROUNDS; round += 1) {
    const longest = IDEAL * (1 - round / ROUNDS) + 0.5;
    const moves = points.map(({ x, y }) => ({ x: -x * PULL, y: -y * PULL }));
    const push = (from: number, to: number, force: (distance: number) => number) => {
      const [a, b, first, second] = [points[from], points[to], moves[from], moves[to]];
      if (a && b && first && second) {
        const [dx, dy] = [a.x - b.x || 0.01, a.y - b.y || 0.01];
        const distance = Math.hypot(dx, dy);
        const [x, y] = [(dx / distance) * force(distance), (dy / distance) * force(distance)];
        first.x += x;
        first.y += y;
        second.x -= x;
        second.y -= y;
      }
    };
    each(points, (_left, _right, from, to) => {
      push(from, to, (distance) => (IDEAL * IDEAL) / distance);
    });
    for (const [from, to] of pairs.values()) {
      push(from, to, (distance) => -(distance * distance) / IDEAL);
    }
    points.forEach((point, index) => {
      const move = moves[index] ?? { x: 0, y: 0 };
      const scale = Math.min(1, longest / (Math.hypot(move.x, move.y) || 1));
      point.x += move.x * scale;
      point.y += move.y * scale;
    });
  }
  // Lie it down if it came out standing.
  const { width, height } = boundsOf(points);
  const upright = height > width;
  const placed = points.map(({ x, y }) => (upright ? { x: y * STRETCH, y: x } : { x: x * STRETCH, y }));
  separate(placed);
  return new Map(refs.map((ref, index) => [ref, placed[index] ?? { x: 0, y: 0 }]));
}

function each(points: Point[], visit: (a: Point, b: Point, i: number, j: number) => void): void {
  points.forEach((left, i) => {
    points.slice(i + 1).forEach((right, offset) => {
      visit(left, right, i, i + 1 + offset);
    });
  });
}

/** Move boxes that still overlap apart, along the side where that takes less. */
function separate(points: Point[]): void {
  for (let round = 0; round < 200; round += 1) {
    let moved = 0;
    each(points, (left, right) => {
      const x = BOX.width + GAP / 2 - Math.abs(left.x - right.x);
      const y = BOX.height + GAP / 2 - Math.abs(left.y - right.y);
      if (x <= 0.5 || y <= 0.5) {
        return;
      }
      moved += 1;
      if (x < y) {
        const step = (left.x < right.x ? -x : x) / 2;
        left.x += step;
        right.x -= step;
      } else {
        const step = (left.y < right.y ? -y : y) / 2;
        left.y += step;
        right.y -= step;
      }
    });
    if (moved === 0) {
      return;
    }
  }
}

export interface View {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** The smallest view that holds every box. */
export function boundsOf(points: Point[]): View {
  if (points.length === 0) {
    return { x: 0, y: 0, width: 0, height: 0 };
  }
  const left = Math.min(...points.map(({ x }) => x)) - BOX.width / 2;
  const top = Math.min(...points.map(({ y }) => y)) - BOX.height / 2;
  return {
    x: left,
    y: top,
    width: Math.max(...points.map(({ x }) => x)) + BOX.width / 2 - left,
    height: Math.max(...points.map(({ y }) => y)) + BOX.height / 2 - top,
  };
}

/** Where a line from the middle of a box to `towards` leaves the box. */
export function edgeOf(box: Point, towards: Point): Point {
  const [dx, dy] = [towards.x - box.x, towards.y - box.y];
  const share = Math.min(
    dx === 0 ? Infinity : BOX.width / 2 / Math.abs(dx),
    dy === 0 ? Infinity : BOX.height / 2 / Math.abs(dy),
  );
  return share === Infinity ? box : { x: box.x + dx * share, y: box.y + dy * share };
}
