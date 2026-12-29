import { describe, expect, it } from "vitest";

import { type ChartShape, guessShape, kindsFor, withKind } from "@/charts/fit";

const bars = [["Action", 7, "10.5"], ["Drama", 3, "8.1"], ["Sports", 5, "9.9"]];

describe("guessShape", () => {
  it("picks a number, a line, a bar and a heat map", () => {
    expect(guessShape(["revenue"], [["67416.51"]])).toEqual({ kind: "number", x: null, y: ["revenue"], series: null });
    expect(guessShape(["month", "n"], [["2022-01-01", 1], ["2022-02-01", 2]])).toEqual({
      kind: "line", x: "month", y: ["n"], series: null,
    });
    expect(guessShape(["category", "n", "average"], bars)).toEqual({
      kind: "bar", x: "category", y: ["n", "average"], series: null,
    });
    const pairs = ["Mon", "Tue", "Wed"].flatMap((day) => ["Store 1", "Store 2"].map((store) => [store, day, 1]));
    expect(guessShape(["store", "day_name", "n"], pairs)).toEqual({
      kind: "heatmap", x: "day_name", y: ["n"], series: "store",
    });
  });

  it("splits a line by a second column, and reads a year as time", () => {
    const rows = ["2022-01-01", "2022-02-01"].flatMap((month) => ["A", "B"].map((store) => [month, store, 1]));
    expect(guessShape(["month", "store", "n"], rows)).toMatchObject({ kind: "line", series: "store" });
    expect(guessShape(["release_year", "films"], [[2005, 1], [2006, 9]])).toMatchObject({
      kind: "line", x: "release_year", y: ["films"],
    });
  });

  it("leaves out figures that would be flat on the same axis", () => {
    expect(guessShape(["store", "rentals", "revenue"], [["A", 40, "60000"], ["B", 30, "50000"]]).y).toEqual(["rentals"]);
  });

  it("falls back to a table", () => {
    const kind = (columns: string[], rows: unknown[][]) => guessShape(columns, rows).kind;
    expect(kind(["n"], [])).toBe("table");
    expect(kind(["title", "rating"], [["A", "G"], ["B", "PG"]])).toBe("table");
    expect(kind(["category", "n"], [["A", 1], ["A", 2]])).toBe("table");
    expect(kind(["n", "n"], [[1, 2]])).toBe("table");
    expect(kind(["first", "last", "n"], Array.from({ length: 30 }, (_, i) => [`F${i}`, `L${i}`, i]))).toBe("table");
  });
});

describe("kindsFor", () => {
  const columns = ["category", "n", "average"];

  it("puts its own kind first and always has a table", () => {
    const shape: ChartShape = { kind: "bar", x: "category", y: ["n"], series: null };
    expect(kindsFor(shape, columns, bars)).toEqual(["bar", "pie", "donut", "table"]);
    expect(kindsFor({ ...shape, y: ["n", "average"] }, columns, bars)).toEqual(["bar", "scatter", "table"]);
    expect(kindsFor({ kind: "table", x: null, y: [], series: null }, ["a"], [["x"], ["y"]])).toEqual(["table"]);
  });

  it("offers no pie for negative figures or dates", () => {
    const shape: ChartShape = { kind: "bar", x: "category", y: ["n"], series: null };
    expect(kindsFor(shape, columns, [["A", -1], ["B", 2]])).toEqual(["bar", "table"]);
    expect(kindsFor({ ...shape, kind: "line" }, columns, [["2022-01-01", 1], ["2022-02-01", 2]])).toEqual([
      "line", "area", "bar", "table",
    ]);
  });

  it("offers lines for two series over time", () => {
    const rows = ["2022-01-01", "2022-02-01"].flatMap((month) => ["A", "B"].map((store) => [month, store, 1]));
    const shape: ChartShape = { kind: "heatmap", x: "month", y: ["n"], series: "store" };
    expect(kindsFor(shape, ["month", "store", "n"], rows)).toEqual(["heatmap", "line", "area", "bar", "table"]);
  });
});

describe("every kind with every result", () => {
  const kinds = ["number", "line", "area", "bar", "pie", "donut", "heatmap", "scatter", "table"] as const;
  const results: [string, string[], unknown[][]][] = [
    ["one figure", ["revenue"], [["67416.51"]]],
    ["one null", ["revenue"], [[null]]],
    ["one text", ["title"], [["Academy Dinosaur"]]],
    ["no rows", ["category", "n"], []],
    ["no columns", [], []],
    ["one row", ["category", "n"], [["Action", 1]]],
    ["two rows", ["category", "n"], [["Action", 1], ["Drama", 2]]],
    ["one column", ["n"], [[1], [2]]],
  ];

  it.each(results)("ends for %s", (_, columns, rows) => {
    for (const kind of kinds) {
      const shapes: ChartShape[] = [
        { kind, x: null, y: [], series: null },
        { kind, x: null, y: columns.slice(-1), series: null },
        { kind, x: "gone", y: ["gone"], series: "gone" },
      ];
      for (const shape of shapes) {
        const offered = kindsFor(shape, columns, rows);
        expect(offered[0]).toBe(kind);
        expect(offered).toContain("table");
        expect(kinds.map((to) => withKind(shape, to, columns, rows).kind)).toEqual(kinds);
      }
    }
  });

  it("offers a number card a table and nothing else", () => {
    const shape: ChartShape = { kind: "number", x: null, y: ["revenue"], series: null };
    expect(kindsFor(shape, ["revenue"], [["67416.51"]])).toEqual(["number", "table"]);
  });
});

describe("withKind", () => {
  const columns = ["category", "n", "average"];
  const bar: ChartShape = { kind: "bar", x: "category", y: ["n", "average"], series: null };

  it("comes back from a table and from points with the same columns", () => {
    for (const kind of ["table", "scatter"] as const) {
      expect(withKind(withKind(bar, kind, columns, bars), "bar", columns, bars)).toEqual(bar);
    }
    expect(withKind(bar, "scatter", columns, bars)).toEqual({
      kind: "scatter", x: "n", y: ["average"], series: "category",
    });
  });

  it("finds columns for a table that never had any", () => {
    const table: ChartShape = { kind: "table", x: null, y: [], series: null };
    expect(withKind(table, "bar", columns, bars)).toEqual(bar);
    expect(kindsFor(table, columns, bars)).toEqual(["table", "bar", "scatter"]);
  });
});
