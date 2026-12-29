import { describe, expect, it } from "vitest";

import { changeFrom } from "@/charts/change";
import { filterFor, sameFilters } from "@/charts/filters";
import { dayNumber, dayOf, formatDate, formatShort, formatTick, formatValue, labelOf, toNumber } from "@/charts/format";
import { gridOf, partsOf } from "@/charts/grid";
import { rankOf } from "@/charts/order";
import { canExportPng, standalone } from "@/charts/png";
import { CATEGORY, chartOf, MONTH, result } from "@/charts/sample";
import { niceTicks, timeTicks } from "@/charts/scales";

describe("dates", () => {
  it("keeps the day as written, whatever the time zone says", () => {
    for (const text of ["2022-03-01", "2022-03-01T00:00:00+00:00", "2022-03-01T00:00:00-11:00", "2022-03-01 00:00:00"]) {
      expect(formatDate(text, "month")).toBe("Mar 2022");
      expect(formatDate(text, "day")).toBe("1 Mar 2022");
      expect(dayOf(dayNumber(text)).getDate()).toBe(1);
    }
  });

  it("writes each unit", () => {
    expect(formatDate("2022-04-01", "quarter")).toBe("Q2 2022");
    expect(formatDate("2022-01-01", "year")).toBe("2022");
    expect(formatDate("2022-03-07", "week")).toBe("Week of 7 Mar 2022");
    expect(formatDate("2022-03-07T14:05:00+00:00", null)).toBe("7 Mar 2022, 14:05");
  });

  it("writes the year on an axis only where it changes", () => {
    const [december, january] = [new Date(2022, 11, 1), new Date(2023, 0, 1)];
    expect(formatTick(december, "month", null)).toBe("Dec 2022");
    expect(formatTick(january, "month", december)).toBe("Jan 2023");
    expect(formatTick(new Date(2023, 1, 1), "month", january)).toBe("Feb");
  });

  it("puts ticks on the points, or on round months when there are many", () => {
    const days = Array.from({ length: 200 }, (_, index) => dayNumber("2022-01-24") + index);
    expect(timeTicks(days, "day", 4).map((tick) => tick.label)).toEqual(["Mar 2022", "May", "Jul"]);
    expect(timeTicks([dayNumber("2022-01-01"), dayNumber("2022-04-01")], "month", 5).map((tick) => tick.label)).toEqual(
      ["Jan 2022", "Apr"],
    );
  });
});

describe("figures", () => {
  it("reads decimals that arrive as text", () => {
    expect(toNumber("67416.51")).toBe(67416.51);
    expect(toNumber("-3")).toBe(-3);
    expect([toNumber(""), toNumber(null), toNumber("12 films"), toNumber(true), toNumber(NaN)]).toEqual([
      null, null, null, null, null,
    ]);
  });

  it("formats in full and short", () => {
    expect(formatValue(67416.5, "money")).toBe("67,416.50");
    expect(formatValue(12.345, "percent")).toBe("12.3%");
    expect(formatValue(0.0042, "number")).toBe("0.0042");
    expect(formatShort(12_900, "number")).toBe("12.9K");
    expect(formatShort(5314.21, "money")).toBe("5,314");
    expect(formatShort(0.99, "money")).toBe("0.99");
    expect(formatShort(0, "money")).toBe("0");
  });

  it("counts change in points between percentages and never divides by zero", () => {
    expect(changeFrom(100, 112, "number")).toEqual({ direction: "up", amount: "12%" });
    expect(changeFrom(10, 12.3, "percent")).toEqual({ direction: "up", amount: "2.3 points" });
    expect(changeFrom(100, 100.01, "number")?.direction).toBe("same");
    expect(changeFrom(0, 5, "number")).toBeNull();
    expect(changeFrom(null, 5, "number")).toBeNull();
    expect(changeFrom(-5, 5, "number")).toBeNull();
  });

  it("picks round ticks, whole for whole numbers", () => {
    expect(niceTicks(0, 223, 3)).toEqual([0, 100, 200, 300]);
    expect(niceTicks(0, 2, 5, true)).toEqual([0, 1, 2]);
    expect(niceTicks(0, 0, 3)).toEqual([0, 0.5, 1]);
  });
});

describe("order", () => {
  const sorted = (values: unknown[]) => {
    const rank = rankOf(values);
    return rank ? [...values].sort((a, b) => rank(a) - rank(b)) : null;
  };

  it("knows weekdays, months and numbers, and leaves other names alone", () => {
    expect(sorted(["Sunday   ", "Friday   ", "Monday   "])).toEqual(["Monday   ", "Friday   ", "Sunday   "]);
    expect(sorted(["Mar", "Jan", "Feb"])).toEqual(["Jan", "Feb", "Mar"]);
    expect(sorted(["10", "9"])).toEqual(["9", "10"]);
    expect(sorted(["PG", "G"])).toBeNull();
    expect(sorted(["Marta", "Jan"])).toBeNull();
  });
});

describe("grid", () => {
  const rows = Array.from({ length: 10 }, (_, index) => ["2022-03-01", `Category ${index}`, 100 - index]);

  it("folds a ninth series and later into Other", () => {
    const grid = gridOf(chartOf("line", { x: "month", y: ["n"], series: "category" }), result([MONTH, CATEGORY, "n"], rows));
    expect(grid?.series).toHaveLength(9);
    expect(grid?.series[8]).toMatchObject({ name: "Other", other: true, filter: null, values: [92 + 91] });
  });

  it("starts at the chosen colour and wraps, without using one twice", () => {
    const chart = chartOf("line", { x: "month", y: ["n"], series: "category", colour: 7 });
    const grid = gridOf(chart, result([MONTH, CATEGORY, "n"], rows));
    const colours = grid?.series.slice(0, 8).map((line) => line.colour);
    expect(colours?.slice(0, 3)).toEqual(["var(--chart-7)", "var(--chart-8)", "var(--chart-1)"]);
    expect(new Set(colours).size).toBe(8);
  });

  it("does not add percentages up", () => {
    const chart = chartOf("line", { x: "month", y: ["n"], series: "category", format: "percent" });
    const grid = gridOf(chart, result([MONTH, CATEGORY, "n"], rows));
    expect(grid?.series[8]).toMatchObject({ name: "Other (average)", values: [91.5] });
  });

  it("sorts dates and leaves a gap where a series has no row", () => {
    const grid = gridOf(
      chartOf("line", { x: "month", y: ["n"], series: "category" }),
      result([MONTH, CATEGORY, "n"], [["2022-02-01", "Action", 2], ["2022-01-01", "Drama", 1]]),
    );
    expect(grid?.categories.map((category) => category.label)).toEqual(["Jan 2022", "Feb 2022"]);
    expect(grid?.series.map((line) => line.values)).toEqual([[null, 2], [1, null]]);
  });

  it("keeps six parts of a pie and gives up on negative ones", () => {
    const chart = chartOf("pie", { x: "category", y: ["n"] });
    const parts = (values: number[]) => {
      const grid = gridOf(chart, result([CATEGORY, "n"], values.map((value, index) => [`C${index}`, value])));
      return grid && partsOf(grid);
    };
    expect(parts([1, 2, 3, 4, 5, 6, 7])?.map((part) => [part.name, part.value])).toEqual([
      ["C6", 7], ["C5", 6], ["C4", 5], ["C3", 4], ["C2", 3], ["Other", 3],
    ]);
    expect(parts([1, 2, 3, 4, 5, 6])).toHaveLength(6);
    expect(parts([5, -1])).toBeNull();
    expect(parts([0, 0])).toBeNull();
  });

  it("is null when the result lacks a column", () => {
    expect(gridOf(chartOf("bar", { x: "gone", y: ["n"] }), result(["n"], [[1]]))).toBeNull();
  });
});

describe("filters", () => {
  const column = { name: "category", column: "public.category.name", unit: null };
  const month = { name: "month", column: "public.rental.rental_date", unit: "month" as const };

  it("filters by the raw value, or by a span of time", () => {
    expect(filterFor(column, "Action")).toEqual({ column: column.column, values: ["Action"] });
    expect(filterFor(column, null)).toEqual({ column: column.column, values: [null] });
    expect(filterFor(month, "2022-03-01T00:00:00+00:00")).toEqual({
      column: month.column,
      unit: "month",
      start: "2022-03-01",
      values: [],
    });
    expect(filterFor({ ...column, column: null }, "Action")).toBeNull();
    expect(filterFor(undefined, "Action")).toBeNull();
  });

  it("compares filters whatever their order", () => {
    const [a, b] = [{ column: "a", values: [1] }, { column: "b", unit: null, values: ["x"] }];
    expect(sameFilters([a, b], [{ column: "b", values: ["x"] }, a])).toBe(true);
    expect(sameFilters([a], [{ column: "a", values: ["1"] }])).toBe(false);
  });

  it("names empty and padded values", () => {
    expect([labelOf(null, null), labelOf("", null), labelOf("Monday   ", null)]).toEqual([
      "No value", "Empty", "Monday",
    ]);
  });
});

describe("png", () => {
  it("replaces classes by the styles they stand for", () => {
    const holder = document.createElement("div");
    holder.innerHTML = '<svg><text class="label" style="fill: rgb(1, 2, 3)">Action</text></svg>';
    document.body.append(holder);
    const svg = holder.querySelector("svg");
    const text = svg ? standalone(svg) : "";
    expect(text).toContain("fill:rgb(1, 2, 3)");
    expect(text).not.toContain("class=");
    expect(svg?.querySelector("text")?.getAttribute("class")).toBe("label");
    holder.remove();
  });

  it("knows which kinds are drawings", () => {
    expect([canExportPng("bar"), canExportPng("number"), canExportPng("table")]).toEqual([true, false, false]);
  });
});
