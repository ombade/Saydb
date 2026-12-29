import { expect, test } from "vitest";

import { columnLabel, notesFor } from "@/dashboards/page/labels";
import { chartData } from "@/dashboards/page/testing";

test("a column is called what a person would call it", () => {
  expect(columnLabel("public.category.name")).toBe("Category");
  expect(columnLabel("public.film.rating")).toBe("Rating");
  expect(columnLabel("public.payment.payment_date")).toBe("Payment date");
  expect(columnLabel("public.customer.store_id")).toBe("Store");
});

test("notes say what a chart doesn't follow", () => {
  const filters = [{ column: "public.category.name", values: ["Action"] }];

  expect(notesFor(chartData({ range_applied: false, truncated: true }), filters)).toEqual([
    "Not narrowed by Category",
    "Date range doesn't apply",
    "Shows the first 2 rows only",
  ]);
  expect(notesFor(chartData({ range_applied: true, narrowed_by: ["public.category.name"] }), filters)).toEqual([]);
});
