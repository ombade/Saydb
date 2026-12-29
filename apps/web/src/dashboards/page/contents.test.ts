import { expect, test } from "vitest";

import { applyEdits, changeChart, duplicateChart, moveChart, resizeChart } from "@/dashboards/page/contents";
import { chart } from "@/dashboards/page/testing";
import type { Contents, PlannedChart } from "@/dashboards/types";

const three: Contents = {
  title: "Sales",
  range: { preset: "all" },
  charts: [chart("a"), chart("b", { width: 4, height: 3 }), chart("c")],
};
const order = (contents: Contents) => contents.charts.map(({ id }) => id).join("");
const planned: PlannedChart = { title: "Total", kind: "number", sql: "select 9", y: ["n"], format: "number" };

test("a chart moves to a place in the list and stops at the ends", () => {
  expect(order(moveChart(three, "a", 1))).toBe("bac");
  expect(order(moveChart(three, "a", 99))).toBe("bca");
  expect(moveChart(three, "a", -1)).toBe(three);
});

test("a size stays within what the API stores", () => {
  expect(resizeChart(three, "a", 20, 9).charts[0]).toMatchObject({ width: 12, height: 3 });
  expect(resizeChart(three, "a", 1, 0).charts[0]).toMatchObject({ width: 3, height: 1 });
  expect(resizeChart(three, "a", 6, 2)).toBe(three);
});

test("a duplicate comes right after the original", () => {
  expect(order(duplicateChart(three, "a", "x"))).toBe("axbc");
});

test("edits add with a size by kind, replace in place, and remove", () => {
  const { contents } = applyEdits(
    three,
    [
      { action: "add", chart: planned },
      { action: "replace", target: "b", chart: { ...planned, title: "Monthly", kind: "line" } },
      { action: "remove", target: "c" },
    ],
    ["n1", "n2", "n3"],
  );

  expect(order(contents)).toBe("abn1");
  expect(contents.charts[1]).toMatchObject({ title: "Monthly", kind: "line", width: 4, height: 3 });
  expect(contents.charts[2]).toMatchObject({ width: 3, height: 1 });
});

test("a chart replaced in words keeps the colour someone picked", () => {
  const picked = changeChart(three, "b", { colour: 5 });
  const { contents } = applyEdits(picked, [{ action: "replace", target: "b", chart: planned }], ["n1"]);

  expect(contents.charts[1]).toMatchObject({ title: "Total", colour: 5 });
});

test("a chart that doesn't fit any more is left out with the reason", () => {
  const full = { ...three, charts: Array.from({ length: 24 }, (_, index) => chart(`f${index}`)) };
  const { contents, leftOut } = applyEdits(full, [{ action: "add", chart: planned }], ["x"]);

  expect(contents).toBe(full);
  expect(leftOut).toEqual([{ title: "Total", reason: "A dashboard holds at most 24 charts." }]);
});
