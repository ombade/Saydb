import { describe, expect, it } from "vitest";

import { daysBefore, daysOf, rangeLabel } from "@/dashboards/period";

const TODAY = new Date(2024, 1, 29); // a leap day

describe("date ranges", () => {
  it("covers whole days up to today", () => {
    expect(daysOf({ preset: "all" }, TODAY)).toBeNull();
    expect(daysOf({ preset: "last_7_days" }, TODAY)).toEqual({ start: "2024-02-23", end: "2024-02-29" });
    expect(daysOf({ preset: "last_12_months" }, TODAY)).toEqual({ start: "2023-03-02", end: "2024-02-29" });
    expect(daysOf({ preset: "last_year" }, TODAY)).toEqual({ start: "2023-01-01", end: "2023-12-31" });
  });

  it("compares with the same number of days before", () => {
    expect(daysBefore({ start: "2024-03-01", end: "2024-03-31" })).toEqual({
      start: "2024-01-30",
      end: "2024-02-29",
    });
    expect(daysBefore(null)).toBeNull();
    expect(daysBefore({ start: "2024-03-01", end: null })).toBeNull();
  });

  it("names a range", () => {
    expect(rangeLabel({ preset: "last_30_days" })).toBe("Last 30 days");
    expect(rangeLabel({ preset: "custom", start: "2022-01-01", end: null })).toMatch(/^From .*2022/);
  });
});
