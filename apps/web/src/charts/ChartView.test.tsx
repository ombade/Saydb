import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ChartTable } from "@/charts/ChartTable";
import { ChartView } from "@/charts/ChartView";
import { CATEGORY, chartOf, MONTH, result } from "@/charts/sample";
import { runsOf } from "@/charts/LineChart";
import type { ChartData, ChartKind, Selection } from "@/dashboards/types";

const films = result([CATEGORY, "n"], [["Action", 64], ["Drama", 62], ["Sports", 74]]);
const bar = chartOf("bar", { title: "Films per category", x: "category", y: ["n"] });
const mark = (name: RegExp | string) => screen.getByRole("button", { name });

describe("ChartView", () => {
  it("names the chart and says what is in it", () => {
    render(<ChartView chart={bar} data={films} />);
    expect(screen.getByRole("figure")).toHaveAccessibleName(
      "Films per category. Bar chart, 3 values. Highest: Sports, 74",
    );
  });

  it.each<ChartKind>(["line", "area", "bar", "pie", "donut", "heatmap", "scatter", "number", "table"])(
    "draws %s with no rows and with one",
    (kind) => {
      const chart = chartOf(kind, {
        x: kind === "scatter" ? "n" : "month",
        y: ["n"],
        series: kind === "heatmap" ? "category" : null,
      });
      const { rerender, container } = render(<ChartView chart={chart} data={result([MONTH, CATEGORY, "n"], [])} />);
      expect(screen.getByText("No data for this period")).toBeInTheDocument();
      const one = kind === "number" ? result(["n"], [[5]]) : result([MONTH, CATEGORY, "n"], [["2022-03-01", "Action", 5]]);
      rerender(<ChartView chart={chart} data={one} />);
      expect(screen.queryByText("No data for this period")).not.toBeInTheDocument();
      expect(container.innerHTML).not.toMatch(/NaN|Infinity|undefined/);
    },
  );

  it("shows a number with its change in words", () => {
    render(<ChartView chart={chartOf("number", { y: ["n"], format: "money" })} data={result(["n"], [["112.5"]])} before={100} />);
    expect(screen.getByText("112.50")).toBeInTheDocument();
    expect(screen.getByText("+13% vs period before")).toBeInTheDocument();
  });

  it("selects by click and by key, with the raw value", async () => {
    const select = vi.fn();
    render(<ChartView chart={bar} data={films} onSelect={select} />);
    await userEvent.click(mark("Drama: N 62"));
    const drama: Selection = {
      chartId: "c1",
      label: "Drama",
      filters: [{ column: "public.category.name", values: ["Drama"] }],
    };
    expect(select).toHaveBeenLastCalledWith(drama);
    await userEvent.keyboard("{ArrowRight}{Enter}");
    expect(select).toHaveBeenLastCalledWith(expect.objectContaining({ label: "Sports" }));
    await userEvent.keyboard("{Home} ");
    expect(select).toHaveBeenLastCalledWith(expect.objectContaining({ label: "Action" }));
  });

  it("is one tab stop and shows the tooltip for the focused mark", async () => {
    render(<ChartView chart={bar} data={films} onSelect={vi.fn()} />);
    await userEvent.tab();
    expect(mark(/^Action/)).toHaveFocus();
    expect(screen.getByRole("tooltip")).toHaveTextContent("Action64N");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    await userEvent.tab();
    expect(document.body).toHaveFocus();
  });

  it("only shows the tooltip on a first tap", () => {
    const select = vi.fn();
    render(<ChartView chart={bar} data={films} onSelect={select} />);
    const tap = () => {
      fireEvent.pointerDown(mark(/^Drama/), { pointerType: "touch" });
      fireEvent.click(mark(/^Drama/));
    };
    tap();
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
    expect(select).not.toHaveBeenCalled();
    tap();
    expect(select).toHaveBeenCalledOnce();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("marks the selected value, only for its own chart", () => {
    const selected = { chartId: "c1", label: "Drama", filters: [{ column: "public.category.name", values: ["Drama"] }] };
    const { rerender } = render(<ChartView chart={bar} data={films} selected={selected} onSelect={vi.fn()} />);
    expect(mark(/^Drama/)).toHaveAttribute("aria-pressed", "true");
    expect(mark(/^Action/)).toHaveAttribute("aria-pressed", "false");
    rerender(<ChartView chart={bar} data={films} selected={{ ...selected, chartId: "c2" }} onSelect={vi.fn()} />);
    expect(mark(/^Drama/)).toHaveAttribute("aria-pressed", "false");
  });

  it("offers no click on Other or on a column that can't be filtered", () => {
    const many = result([CATEGORY, "n"], Array.from({ length: 9 }, (_, index) => [`C${index}`, 9 - index]));
    const { rerender } = render(<ChartView chart={{ ...bar, kind: "donut" }} data={many} onSelect={vi.fn()} />);
    expect(screen.getByRole("img", { name: /^Other/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Other/ })).not.toBeInTheDocument();
    rerender(<ChartView chart={bar} data={result(["category", "n"], films.rows)} onSelect={vi.fn()} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("gives a heat map cell two filters", async () => {
    const select = vi.fn();
    const data = result([MONTH, CATEGORY, "n"], [["2022-03-01T00:00:00+00:00", "Action", 5], ["2022-04-01T00:00:00+00:00", "Drama", 6]]);
    render(<ChartView chart={chartOf("heatmap", { x: "month", y: ["n"], series: "category" })} data={data} onSelect={select} />);
    await userEvent.click(mark(/^Mar 2022, Action/));
    expect(select).toHaveBeenCalledWith({
      chartId: "c1",
      label: "Mar 2022, Action",
      filters: [
        { column: "public.rental.rental_date", unit: "month", start: "2022-03-01", values: [] },
        { column: "public.category.name", values: ["Action"] },
      ],
    });
    await userEvent.keyboard("{ArrowDown}");
    expect(screen.getByRole("img", { name: "Mar 2022, Drama: No data" })).toHaveFocus();
  });

  it("draws bars when a pie has a negative value", () => {
    render(<ChartView chart={{ ...bar, kind: "pie" }} data={result([CATEGORY, "n"], [["A", 5], ["B", -2]])} />);
    expect(screen.getByRole("figure")).toHaveAccessibleName(/Bar chart/);
  });

  it("claims no share when rows are missing", async () => {
    const pie = { ...bar, kind: "pie" as const };
    const { rerender } = render(<ChartView chart={pie} data={films} />);
    expect(screen.getByRole("img", { name: /^Sports/ })).toHaveAccessibleName("Sports: N 74, 37% of the total");
    rerender(<ChartView chart={pie} data={{ ...films, truncated: true }} />);
    expect(screen.getByRole("img", { name: /^Sports/ })).toHaveAccessibleName("Sports: N 74");
    await userEvent.tab();
    expect(screen.getByRole("tooltip")).not.toHaveTextContent("%");
  });

  it("shows hostile text as text", async () => {
    const hostile = '<img src=x onerror="alert(1)">';
    const { container } = render(<ChartView chart={bar} data={result([CATEGORY, "n"], [[hostile, 1], ["B", 2]])} />);
    await userEvent.tab();
    expect(screen.getByRole("tooltip")).toHaveTextContent(hostile);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByRole("tooltip").querySelector("img")).toBeNull();
  });

  it("keeps the tooltip inside the full screen element", async () => {
    const { container } = render(<ChartView chart={bar} data={films} />);
    Object.defineProperty(document, "fullscreenElement", { configurable: true, value: container });
    try {
      await userEvent.tab();
      expect(container).toContainElement(screen.getByRole("tooltip"));
    } finally {
      Reflect.deleteProperty(document, "fullscreenElement");
    }
  });

  it("breaks a line at a null", () => {
    expect(runsOf([1, 2, null, 3]).map((run) => run.map((point) => point.index))).toEqual([[0, 1], [3]]);
  });
});

describe("ChartTable", () => {
  const data: ChartData = result([CATEGORY, MONTH, "revenue"], [
    ["Action", "2022-03-01", "5314.2"],
    ["Drama", "2022-04-01", "12.5"],
  ]);
  const chart = chartOf("table", { y: ["revenue"], format: "money" });

  it("formats cells and filters by a clicked one", async () => {
    const select = vi.fn();
    render(<ChartTable chart={chart} data={data} onSelect={select} />);
    const table = within(screen.getByRole("table", { name: "Rentals" }));
    expect(table.getByText("5,314.20")).toBeInTheDocument();
    await userEvent.click(table.getByRole("button", { name: "Mar 2022" }));
    expect(select).toHaveBeenCalledWith({
      chartId: "c1",
      label: "Mar 2022",
      filters: [{ column: "public.rental.rental_date", unit: "month", start: "2022-03-01", values: [] }],
    });
    await userEvent.keyboard("{ArrowDown}{ArrowLeft}{Enter}");
    expect(select).toHaveBeenLastCalledWith(expect.objectContaining({ label: "Drama" }));
  });

  it("sorts by a column", async () => {
    render(<ChartTable chart={chart} data={data} />);
    await userEvent.click(screen.getByRole("button", { name: "Revenue" }));
    expect(screen.getAllByRole("row")[1]).toHaveTextContent("Drama");
  });
});
