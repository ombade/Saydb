import { describe, expect, it } from "vitest";

import { highlight } from "@/charts/highlight";
import { CATEGORY, chartOf, MONTH, result } from "@/charts/sample";

const line = chartOf("line", { x: "month", y: ["n"] });
const bar = chartOf("bar", { x: "category", y: ["n"] });
const months = (...values: (number | null)[]) =>
  result([MONTH, "n"], values.map((value, index) => [`2022-0${index + 1}-01`, value]));
const today = new Date(2022, 3, 10);

describe("highlight", () => {
  it("compares the last two complete periods", () => {
    expect(highlight(line, months(80, 100, 112), { today })).toBe("Mar 2022 was 12% above Feb 2022.");
    expect(highlight(line, months(100, 80), { today })).toBe("Feb 2022 was 20% below Jan 2022.");
  });

  it("skips the period that has today in it", () => {
    expect(highlight(line, months(80, 100, 112, 5), { today })).toBe("Mar 2022 was 12% above Feb 2022.");
    expect(highlight(line, months(80, 100, 112, 5), { today: new Date(2022, 4, 1) })).toBe(
      "Apr 2022 was 96% below Mar 2022.",
    );
  });

  it("says nothing it can't know", () => {
    expect(highlight(line, months(0, 5), { today })).toBeNull();
    expect(highlight(line, months(5), { today })).toBeNull();
    expect(highlight(line, result(["month", "n"], [["2022-01-01", 1], ["2022-02-01", 2]]), { today })).toBeNull();
    const twice = result([MONTH, "n"], [["2022-01-01", 1], ["2022-01-01", 2], ["2022-02-01", 4]]);
    expect(highlight(line, twice, { today })).toBeNull();
  });

  it("names the leader of a bar or pie", () => {
    const data = result([CATEGORY, "n"], [["Animation", 434], ["Action", 512], ["Drama", 10]]);
    expect(highlight(bar, data)).toBe("Action leads with 512, 18% more than Animation.");
    expect(highlight({ ...bar, kind: "pie" }, data)).toBe("Action leads with 512, 18% more than Animation.");
    expect(highlight(bar, { ...data, truncated: true })).toBeNull();
  });

  it("handles ties, zero and one value", () => {
    const of = (...rows: unknown[][]) => highlight(bar, result([CATEGORY, "n"], rows));
    expect(of(["A", 5], ["B", 5], ["C", 1])).toBe("A and B lead with 5 each.");
    expect(of(["A", 5], ["B", 5], ["C", 5])).toBeNull();
    expect(of(["A", 5], ["B", 0])).toBe("A leads with 5.");
    expect(of(["A", 584], ["B", 15])).toBe("A leads with 584, 39 times B.");
    expect(of(["A", 0], ["B", 0])).toBeNull();
    expect(of(["A", 5])).toBeNull();
    expect(of([null, 5], ["B", 1])).toBeNull();
  });

  it("compares a number with the period before", () => {
    const number = chartOf("number", { y: ["n"] });
    const data = result(["n"], [["112.00"]]);
    expect(highlight(number, data, { before: 100 })).toBe("Up 12% on the period before.");
    expect(highlight(number, data, { before: 200 })).toBe("Down 44% on the period before.");
    expect(highlight(number, data, { before: 0 })).toBeNull();
    expect(highlight(number, data)).toBeNull();
  });

  it("stays quiet for the other kinds and for no rows", () => {
    expect(highlight({ ...bar, kind: "heatmap", series: "category" }, result([CATEGORY, "n"], [["A", 1]]))).toBeNull();
    expect(highlight({ ...bar, kind: "table" }, result([CATEGORY, "n"], [["A", 1]]))).toBeNull();
    expect(highlight(bar, result([CATEGORY, "n"], []))).toBeNull();
  });
});
