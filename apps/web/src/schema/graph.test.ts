import { expect, test } from "vitest";

import type { Relationship, Table } from "@/connections/knowledge";
import { firstQuery } from "@/schema/first-query";
import { arrange, BOX, edgeOf, linksBetween, neighbours, type Point } from "@/schema/graph";

const link = (source: string, target: string, confirmed: boolean | null = null) =>
  ({ id: `${source}-${target}`, source, target, kind: "inferred", confirmed }) as Relationship;
const table = (ref: string, columns: [string, string][] = []) =>
  ({ ref, columns: columns.map(([name, pii]) => ({ name, pii })) }) as Table;

function overlaps(points: Point[]): number {
  return points.flatMap((left, index) =>
    points
      .slice(index + 1)
      .filter(({ x, y }) => Math.abs(x - left.x) < BOX.width && Math.abs(y - left.y) < BOX.height),
  ).length;
}

test("no two boxes overlap, and the same schema gives the same picture", () => {
  const refs = Array.from({ length: 50 }, (_, index) => `t${index}`);
  const links = refs.slice(1, 40).map((ref, index) => link(ref, `t${Math.floor(index / 4)}`));
  const placed = arrange(refs, links);
  expect(placed.size).toBe(50);
  expect([...placed.values()].every(({ x, y }) => Number.isFinite(x) && Number.isFinite(y))).toBe(true);
  expect(overlaps([...placed.values()])).toBe(0);
  expect(arrange(refs, links)).toEqual(placed);
  expect(arrange([], [])).toEqual(new Map());
  expect(overlaps([...arrange(["a", "b"], []).values()])).toBe(0);
});

test("a removed link and one to a hidden table don't count", () => {
  const links = [link("a", "b"), link("a", "c", false), link("b", "hidden")];
  const shown = linksBetween([table("a"), table("b"), table("c")], links);
  expect(shown.map(({ id }) => id)).toEqual(["a-b"]);
  expect(neighbours("a", shown)).toEqual(new Set(["a", "b"]));
});

test("a line leaves the box at its edge", () => {
  expect(edgeOf({ x: 0, y: 0 }, { x: 1000, y: 0 })).toEqual({ x: BOX.width / 2, y: 0 });
  expect(edgeOf({ x: 0, y: 0 }, { x: 0, y: -500 })).toEqual({ x: 0, y: -BOX.height / 2 });
});

test("the first query leaves out personal data and quotes odd names", () => {
  const people = table("public.Order", [["id", "none"], ["email", "email"], ["Total due", "none"]]);
  expect(firstQuery(people, "postgres")).toBe('select id, "Total due"\nfrom public."Order"\nlimit 100');
  expect(firstQuery(people, "mysql")).toContain("`Total due`");
  expect(firstQuery(table("shop.orders", [["_id", "none"]]), "mongodb")).toContain('"collection": "orders"');
});
