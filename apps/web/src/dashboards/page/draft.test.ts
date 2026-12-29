import { expect, test } from "vitest";

import { removeChart } from "@/dashboards/page/contents";
import { type Draft, draftOf, draftReducer, isStored, saveIsDue } from "@/dashboards/page/draft";
import { chart, dashboard } from "@/dashboards/page/testing";

const rename = (draft: Draft, title: string) =>
  draftReducer(draft, { type: "change", update: (contents) => ({ ...contents, title }) });

test("undo brings a removed chart back, redo removes it again, a new change ends redo", () => {
  const start = draftOf(dashboard());
  const removed = draftReducer(start, { type: "change", update: (contents) => removeChart(contents, "a") });
  const undone = draftReducer(removed, { type: "undo" });

  expect(removed.present.charts).toHaveLength(1);
  expect(undone.present).toBe(start.present);
  expect(saveIsDue(undone)).toBe(false);
  expect(draftReducer(undone, { type: "redo" }).present).toBe(removed.present);
  expect(rename(undone, "Other").future).toEqual([]);
});

test("a change that changes nothing isn't a step to undo", () => {
  const start = draftOf(dashboard());
  expect(draftReducer(start, { type: "change", update: (contents) => contents })).toBe(start);
});

test("a failed save waits for the next change, and a conflict for the person", () => {
  const changed = rename(draftOf(dashboard()), "Two");
  const failure = { type: "failed", error: new Error("offline"), contents: changed.present } as const;
  const failed = draftReducer(changed, { ...failure, conflict: false });

  expect(saveIsDue(changed)).toBe(true);
  expect(saveIsDue(failed)).toBe(false);
  expect(saveIsDue(rename(failed, "Three"))).toBe(true);
  const conflict = draftReducer(changed, { ...failure, conflict: true });
  expect(saveIsDue(rename(conflict, "Three"))).toBe(false);
});

test("a newer copy replaces an untouched dashboard, never someone's work", () => {
  const start = draftOf(dashboard());
  const newer = { type: "load", dashboard: dashboard({ version: 5 }), onlyIfUntouched: true } as const;

  expect(draftReducer(start, newer).version).toBe(5);
  const changed = rename(start, "Mine");
  expect(draftReducer(changed, newer)).toBe(changed);
});

test("a chart counts as stored only with the same query", () => {
  const draft = draftOf(dashboard());
  expect(isStored(draft, chart("a", { kind: "line", width: 12 }))).toBe(true);
  expect(isStored(draft, chart("a", { sql: "select other" }))).toBe(false);
  expect(isStored(draft, chart("new"))).toBe(false);
});
