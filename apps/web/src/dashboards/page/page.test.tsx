import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";

import type { ChartViewProps } from "@/charts/ChartView";
import { chart, chartData, dashboard } from "@/dashboards/page/testing";
import type { Dashboard } from "@/dashboards/types";
import { renderAt, stubApi } from "@/test/render";

// A list of buttons stands in for the drawing, which has its own tests.
vi.mock("@/charts/ChartView", () => ({
  ChartView: ({ chart, data, before, onSelect }: ChartViewProps) => (
    <div data-testid={`view-${chart.id}`} data-before={before ?? ""}>
      {data.rows.map((row) => (
        <button
          key={String(row[0])}
          onClick={() =>
            onSelect?.({
              chartId: chart.id,
              label: String(row[0]),
              filters: [{ column: "public.category.name", values: [String(row[0])] }],
            })
          }
        >
          {String(row[0])}
        </button>
      ))}
    </div>
  ),
}));

type Replies = Parameters<typeof stubApi>[0];

const run = (id: string) => `POST /v1/dashboards/d1/charts/${id}/run`;
const error = (code: string, message: string, details = {}) => ({
  error: { code, message, details, trace_id: null },
});

function open(shown: Dashboard, replies: Replies = {}) {
  const requests = stubApi({
    "GET /v1/me": {
      status: 200,
      body: { user_id: "u1", tenant_id: "t1", role: "analyst", memberships: [] },
    },
    "GET /v1/connections": { status: 200, body: [] },
    "GET /v1/dashboards": { status: 200, body: [] },
    "GET /v1/dashboards/d1": { status: 200, body: shown },
    "PUT /v1/dashboards/d1": { status: 200, body: { ...shown, version: shown.version + 1 } },
    [run("a")]: { status: 200, body: chartData() },
    [run("b")]: { status: 200, body: chartData() },
    ...replies,
  });
  const router = renderAt("/dashboards/d1");
  const bodies = async <Body,>(method: string, path: string) =>
    Promise.all(
      requests
        .filter((request) => request.method === method && request.url.endsWith(path))
        .map(async (request) => (await request.clone().json()) as Body),
    );
  return { router, bodies };
}

interface Ran {
  range: { start: string; end: string } | null;
  filters: { column: string }[];
}
type Saved = Pick<Dashboard, "title" | "range" | "charts" | "version">;

const card = (title: string) => screen.findByRole("article", { name: title });
const titles = () => screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);

beforeEach(() => {
  localStorage.clear();
});

test("a clicked value narrows the other charts, not its own; a second click clears it", async () => {
  const { bodies } = open(dashboard());
  const action = await within(await card("Chart a")).findByRole("button", { name: "Action" });
  await userEvent.click(action);

  expect(await screen.findByText("Category: Action")).toBeInTheDocument();
  await waitFor(async () => {
    expect((await bodies<Ran>("POST", "/charts/b/run")).at(-1)?.filters).toEqual([
      { column: "public.category.name", values: ["Action"] },
    ]);
  });
  expect(await bodies<Ran>("POST", "/charts/a/run")).toHaveLength(1);
  // The stub says b wasn't narrowed, and the card has to say so.
  expect(await within(await card("Chart b")).findByText("Not narrowed by Category")).toBeInTheDocument();

  await userEvent.click(action);
  expect(screen.queryByText("Category: Action")).not.toBeInTheDocument();
  expect(screen.queryByText("Not narrowed by Category")).not.toBeInTheDocument();
});

test("the rows behind a value open with its filter", async () => {
  const { bodies } = open(dashboard(), {
    "POST /v1/dashboards/d1/charts/a/rows": {
      status: 200,
      body: { columns: ["title"], rows: [["ACADEMY DINOSAUR"]], truncated: false, sql: "" },
    },
  });
  await userEvent.click(await within(await card("Chart a")).findByRole("button", { name: "Action" }));
  await userEvent.click(await screen.findByRole("button", { name: "See the rows" }));

  const dialog = await screen.findByRole("dialog", { name: "Category: Action" });
  expect(await within(dialog).findByRole("cell", { name: "ACADEMY DINOSAUR" })).toBeInTheDocument();
  expect((await bodies<Ran>("POST", "/charts/a/rows"))[0]?.filters).toHaveLength(1);
});

test("a failing chart says why and can be tried again; the other isn't touched", async () => {
  const { bodies } = open(dashboard(), {
    [run("a")]: [
      { status: 504, body: error("query_timeout", "the query took too long", { hint: "Pick fewer days." }) },
      { status: 200, body: chartData() },
    ],
  });
  const failing = await card("Chart a");
  expect(await within(failing).findByRole("alert")).toHaveTextContent("the query took too longPick fewer days.");
  expect(await within(await card("Chart b")).findByTestId("view-b")).toBeInTheDocument();

  await userEvent.click(within(failing).getByRole("button", { name: "Try again: Chart a" }));
  expect(await within(failing).findByTestId("view-a")).toBeInTheDocument();
  expect(await bodies("POST", "/charts/b/run")).toHaveLength(1);
});

test("a table the viewer may not read is explained, without a retry", async () => {
  open(dashboard(), {
    [run("a")]: {
      status: 422,
      body: error("guard_rejected", "unknown table, or not permitted: public.staff", { rule: "table" }),
    },
  });
  const refused = await card("Chart a");
  expect(await within(refused).findByText("You don't have access to this data")).toBeInTheDocument();
  expect(within(refused).queryByRole("button", { name: /Try again/ })).not.toBeInTheDocument();
});

test("someone who may only look gets no way to change anything", async () => {
  const { bodies } = open(dashboard({ mine: false, can_edit: false, shared: true }));
  const shown = await card("Chart a");
  await within(shown).findByTestId("view-a");

  for (const name of [/^Move/, /^Resize/, "Undo", "Share", "Stop sharing", "Sales"]) {
    expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  }
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  expect(screen.getByText("By Ada")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Make a copy" })).toBeInTheDocument();
  await userEvent.click(within(shown).getByRole("button", { name: "Options for Chart a" }));
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(
    expect.arrayContaining(["Show as table", "Show SQL", "Open in SQL editor"]),
  );
  expect(screen.queryByRole("menuitem", { name: "Remove" })).not.toBeInTheDocument();
  await userEvent.keyboard("{Escape}");

  // The dates can be changed, but only for this person.
  await userEvent.click(screen.getByRole("button", { name: "Dates: All dates" }));
  await userEvent.click(screen.getByRole("button", { name: "Last year" }));
  await waitFor(async () => {
    expect(await bodies("POST", "/charts/a/run")).toHaveLength(2);
  });
  await new Promise((resolve) => setTimeout(resolve, 1_000));
  expect(await bodies("PUT", "/dashboards/d1")).toHaveLength(0);
});

test("the keyboard moves and resizes a chart, says so, and the result is saved once", async () => {
  const { bodies } = open(dashboard());
  await card("Chart a");
  screen.getByRole("button", { name: "Move Chart a" }).focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(titles()).toEqual(["Chart b", "Chart a"]);
  expect(screen.getByText("Chart a is now 2 of 2.")).toBeInTheDocument();

  screen.getByRole("button", { name: "Resize Chart a" }).focus();
  await userEvent.keyboard("{ArrowRight}{ArrowDown}{ArrowDown}");
  expect(screen.getByText("Chart a is 7 of 12 columns wide and 3 rows high.")).toBeInTheDocument();

  expect(await screen.findByText("Saved")).toBeInTheDocument();
  const saves = await bodies<Saved>("PUT", "/dashboards/d1");
  expect(saves).toHaveLength(1);
  expect(saves[0]?.version).toBe(1);
  expect(saves[0]?.charts.map(({ id, width, height }) => [id, width, height])).toEqual([
    ["b", 6, 2],
    ["a", 7, 3],
  ]);
});

test("Ctrl+Z brings a removed chart back", async () => {
  open(dashboard());
  await userEvent.click(within(await card("Chart a")).getByRole("button", { name: "Options for Chart a" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Remove" }));
  expect(titles()).toEqual(["Chart b"]);

  await userEvent.keyboard("{Control>}z{/Control}");
  expect(titles()).toEqual(["Chart a", "Chart b"]);
});

test("a chart can be given another colour, by name", async () => {
  open(dashboard());
  const shown = await card("Chart a");
  await within(shown).findByTestId("view-a");
  await userEvent.click(within(shown).getByRole("button", { name: "Options for Chart a" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Colour" }));
  expect(await screen.findByRole("menuitemradio", { name: "Blue" })).toBeChecked();
  await userEvent.click(screen.getByRole("menuitemradio", { name: "Violet" }));

  await userEvent.click(within(shown).getByRole("button", { name: "Options for Chart a" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Colour" }));
  expect(await screen.findByRole("menuitemradio", { name: "Violet" })).toBeChecked();
});

test("leaving the page saves a change that was still waiting", async () => {
  const { router, bodies } = open(dashboard());
  await userEvent.click(await screen.findByRole("button", { name: "Sales" }));
  await userEvent.clear(screen.getByRole("textbox", { name: "Title of the dashboard" }));
  await userEvent.keyboard("Store sales{Enter}");
  await router.navigate("/");

  await waitFor(async () => {
    expect((await bodies<Saved>("PUT", "/dashboards/d1")).map(({ title }) => title)).toEqual(["Store sales"]);
  });
});

test("a conflict stops saving, and their version can be loaded", async () => {
  const theirs = dashboard({ title: "Their title", version: 4 });
  const { bodies } = open(dashboard(), {
    "GET /v1/dashboards/d1": [
      { status: 200, body: dashboard() },
      { status: 200, body: theirs },
    ],
    "PUT /v1/dashboards/d1": { status: 409, body: error("conflict", "this dashboard was changed somewhere else") },
  });
  await card("Chart a");
  screen.getByRole("button", { name: "Move Chart a" }).focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(await screen.findByText("Someone else changed this dashboard")).toBeInTheDocument();
  await userEvent.keyboard("{ArrowLeft}");

  await userEvent.click(screen.getByRole("button", { name: "Load their version" }));
  expect(await screen.findByRole("heading", { level: 1, name: "Their title" })).toBeInTheDocument();
  expect(screen.queryByText("Someone else changed this dashboard")).not.toBeInTheDocument();
  expect(await bodies("PUT", "/dashboards/d1")).toHaveLength(1);
});

test("changing in words adds a chart, reads it only after saving, and can be undone", async () => {
  const added = { title: "Top customers", kind: "bar", sql: "select top", x: "name", y: ["n"], format: "number" };
  const { bodies } = open(dashboard({ charts: [chart("a")] }), {
    "POST /v1/dashboards/d1/edit": {
      status: 200,
      body: {
        edits: [{ action: "add", target: null, chart: added }],
        note: "Added the top customers.",
        left_out: [{ title: "Profit", reason: "There are no costs in the database." }],
        trace_id: "",
      },
    },
  });
  await card("Chart a");
  await userEvent.type(screen.getByRole("textbox", { name: "What to change" }), "add top customers{Enter}");

  expect(await screen.findByText("Added the top customers.")).toBeInTheDocument();
  expect(screen.getByText(/Left out “Profit”: There are no costs/)).toBeInTheDocument();
  expect(within(await card("Top customers")).getByText("Loading")).toBeInTheDocument();
  await waitFor(async () => {
    expect(await bodies("PUT", "/dashboards/d1")).toHaveLength(1);
  });
  const id = (await bodies<Saved>("PUT", "/dashboards/d1"))[0]?.charts[1]?.id ?? "";
  expect(id).toMatch(/^[A-Za-z0-9_-]{1,40}$/);
  await waitFor(async () => {
    expect(await bodies("POST", `/charts/${id}/run`)).toHaveLength(1);
  });

  await userEvent.click(screen.getByRole("button", { name: "Undo this" }));
  expect(titles()).toEqual(["Chart a"]);
});

test("a number is compared with the days before the range", async () => {
  const number = chart("a", { kind: "number", x: null, y: ["revenue"], width: 3, height: 1 });
  const figure = (value: string) => ({
    status: 200,
    body: chartData({
      columns: [{ name: "revenue", column: null, unit: null }],
      rows: [[value]],
      range_applied: true,
    }),
  });
  const { bodies } = open(
    dashboard({ charts: [number], range: { preset: "custom", start: "2022-03-01", end: "2022-03-31" } }),
    { [run("a")]: [figure("200"), figure("150")] },
  );

  await waitFor(() => {
    expect(screen.getByTestId("view-a")).toHaveAttribute("data-before", "150");
  });
  expect((await bodies<Ran>("POST", "/charts/a/run")).map(({ range }) => range)).toEqual([
    { start: "2022-03-01", end: "2022-03-31" },
    { start: "2022-01-29", end: "2022-02-28" },
  ]);
});

test("an unknown dashboard says so", async () => {
  open(dashboard(), { "GET /v1/dashboards/d1": { status: 404, body: error("not_found", "gone") } });
  expect(
    await screen.findByText("That dashboard doesn't exist, or isn't shared with you."),
  ).toBeInTheDocument();
});

test("an empty dashboard asks for a chart in words", async () => {
  open(dashboard({ charts: [] }));
  expect(await screen.findByText("What would you like to see first?")).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Describe a chart" })).toBeInTheDocument();
});
