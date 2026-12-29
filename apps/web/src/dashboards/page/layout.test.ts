import { expect, test } from "vitest";

import { type Box, dropAt, lengthOf, tracksIn } from "@/dashboards/page/layout";

const box = (id: string, left: number, top: number): Box => ({ id, left, top, width: 100, height: 100 });
const boxes = [box("a", 0, 0), box("b", 116, 0), box("c", 0, 116)];

test("a card lands before or after the one nearest to the pointer", () => {
  expect(dropAt(boxes, "a", { x: 200, y: 50 }, false)).toEqual({ beside: "b", after: true, place: 1 });
  expect(dropAt(boxes, "c", { x: 10, y: 50 }, false)).toEqual({ beside: "a", after: false, place: 0 });
});

test("no line is shown where dropping changes nothing", () => {
  expect(dropAt(boxes, "a", { x: 50, y: 50 }, false)).toBeNull();
  expect(dropAt(boxes, "a", { x: 120, y: 50 }, false)).toBeNull();
});

test("on a phone the upper and lower half decide", () => {
  expect(dropAt(boxes, "a", { x: 10, y: 200 }, true)).toEqual({ beside: "c", after: true, place: 2 });
});

test("lengths snap to whole columns", () => {
  expect(lengthOf(3, 80, 16)).toBe(272);
  expect(tracksIn(272, 80, 16)).toBe(3);
  expect(tracksIn(330, 80, 16)).toBe(4);
});
