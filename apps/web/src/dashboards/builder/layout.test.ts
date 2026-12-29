import { expect, test } from "vitest";

import { chart } from "@/dashboards/builder/fixtures";
import { arrange, newChartId } from "@/dashboards/builder/layout";

const sizes = (kinds: Parameters<typeof chart>[1][]) =>
  arrange(kinds.map((kind, index) => chart(`Chart ${index}`, kind))).map(
    ({ kind, width, height }) => `${kind} ${width}x${height}`,
  );

test("number cards come first, and a lone chart over time leads with the whole row", () => {
  expect(sizes(["line", "number", "bar", "table"])).toEqual([
    "number 3x1",
    "line 12x2",
    "bar 6x2",
    "table 6x2",
  ]);
});

test("a chart over time that isn't first, or isn't the only one, takes half the row", () => {
  expect(sizes(["bar", "line"])).toEqual(["bar 6x2", "line 6x2"]);
  expect(sizes(["line", "area"])).toEqual(["line 6x2", "area 6x2"]);
});

test("ids are unique and fit the API's pattern", () => {
  const ids = arrange(Array.from({ length: 8 }, () => chart("Same", "bar"))).map(({ id }) => id);

  expect(new Set(ids).size).toBe(8);
  for (const id of [...ids, newChartId(ids)]) {
    expect(id).toMatch(/^[A-Za-z0-9_-]{1,40}$/);
  }
});
