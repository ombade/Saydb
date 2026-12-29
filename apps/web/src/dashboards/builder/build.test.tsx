import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";

import { chart, dashboard, FORM, me, PAGILA, PLAN } from "@/dashboards/builder/fixtures";
import type { Dashboard } from "@/dashboards/types";
import { renderAt, stubApi } from "@/test/render";

const PLANNING = "POST /v1/connections/c1/dashboards/plan";
const REQUEST = "Sales for the CEO";
const asForm = { status: 200, body: { kind: "form", form: FORM, plan: null } };
const asPlan = { status: 200, body: { kind: "plan", form: null, plan: PLAN } };
const refused = {
  status: 429,
  body: {
    error: {
      code: "budget_exceeded",
      message: "this workspace has used its questions for today",
      details: { hint: "The budget resets at midnight UTC." },
      trace_id: null,
    },
  },
};

function start(replies: Parameters<typeof stubApi>[0], role: "admin" | "analyst" = "analyst") {
  const requests = stubApi({
    "GET /v1/me": me(role),
    "GET /v1/connections": { status: 200, body: [PAGILA] },
    "GET /v1/dashboards": { status: 200, body: [] },
    "POST /v1/dashboards": { status: 201, body: dashboard({ id: "made" }) },
    "GET /v1/dashboards/made": { status: 200, body: dashboard({ id: "made" }) },
    ...replies,
  });
  return { requests, router: renderAt("/dashboards") };
}

const box = () => screen.findByLabelText("What the dashboard should show");
const press = async (name: string | RegExp) => {
  await userEvent.click(await screen.findByRole("button", { name }));
};

async function describeIt() {
  await userEvent.type(await box(), REQUEST);
  await press("Plan it");
}

async function bodies(requests: Request[], ending: string): Promise<unknown[]> {
  const sent = requests.filter(({ method, url }) => method === "POST" && url.endsWith(ending));
  return Promise.all(sent.map((request) => request.clone().json() as Promise<unknown>));
}

test("from a request through the form and the plan to a dashboard", async () => {
  const { requests, router } = start({ [PLANNING]: [asForm, asPlan] });

  await describeIt();
  expect(await screen.findByRole("heading", { level: 1, name: "A few quick questions" })).toHaveFocus();
  const period = screen.getByRole("group", { name: "Which period?" });
  expect(within(period).getByRole("radio", { name: /Last 12 months.*Suggested/ })).toBeChecked();
  await userEvent.click(within(period).getByRole("radio", { name: "This year" }));
  await press("Continue");

  expect(await screen.findByRole("heading", { level: 1, name: "Here's my plan" })).toHaveFocus();
  expect(screen.getByText("Profit: No table holds costs.")).toBeInTheDocument();
  expect(screen.getByText("Refunds are not counted.")).toBeInTheDocument();
  expect(screen.getByLabelText("Period")).toHaveValue("last_12_months");
  expect(await bodies(requests, "/v1/dashboards")).toEqual([]);

  await userEvent.click(screen.getByRole("checkbox", { name: /Top films/ }));
  await userEvent.clear(screen.getByLabelText("Title"));
  await userEvent.type(screen.getByLabelText("Title"), "Sales");
  await userEvent.selectOptions(screen.getByLabelText("Period"), "This year");
  await press("Build 2 charts");

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/dashboards/made");
  });
  const [first, second] = await bodies(requests, "/plan");
  expect(first).toMatchObject({ request: REQUEST, answers: [], skip_questions: false });
  expect(second).toMatchObject({
    request: REQUEST,
    answers: [
      { question: "Which period?", answer: "This year" },
      { question: "What counts as revenue?", answer: "Payments received" },
    ],
  });
  const [made] = (await bodies(requests, "/v1/dashboards")) as Dashboard[];
  expect(made).toMatchObject({
    connection_id: "c1",
    title: "Sales",
    request: REQUEST,
    range: { preset: "this_year" },
    charts: [
      { title: "Total revenue", width: 3, height: 1 },
      { title: "Revenue by month", width: 12, height: 2 },
    ],
  });
  expect(made?.charts).toHaveLength(2);
  expect(new Set(made?.charts.map(({ id }) => id)).size).toBe(2);
});

test("Use the suggestions sends the suggested answers, whatever was picked", async () => {
  const { requests } = start({ [PLANNING]: [asForm, asPlan] });

  await describeIt();
  await userEvent.click(await screen.findByRole("radio", { name: "Rental rate" }));
  await press("Use the suggestions");

  await screen.findByRole("heading", { name: "Here's my plan" });
  expect((await bodies(requests, "/plan"))[1]).toMatchObject({
    answers: [
      { question: "Which period?", answer: "Last 12 months" },
      { question: "What counts as revenue?", answer: "Payments received" },
    ],
  });
});

test("an own answer is sent, and an empty one is asked for", async () => {
  const { requests } = start({ [PLANNING]: [asForm, asPlan] });

  await describeIt();
  const period = await screen.findByRole("group", { name: "Which period?" });
  await userEvent.click(within(period).getByRole("radio", { name: "Something else" }));
  await press("Continue");
  const own = screen.getByLabelText("Your answer: Which period?");
  expect(own).toHaveFocus();
  expect(own).toHaveAccessibleDescription("Type an answer, or pick one above.");
  expect(await bodies(requests, "/plan")).toHaveLength(1);

  await userEvent.type(own, "Summer 2022");
  await press("Continue");

  await screen.findByRole("heading", { name: "Here's my plan" });
  expect((await bodies(requests, "/plan"))[1]).toMatchObject({
    answers: [{ answer: "Summer 2022" }, { answer: "Payments received" }],
  });
});

test("a clear request goes straight to the plan, and going back asks nothing again", async () => {
  const { requests } = start({ [PLANNING]: asPlan });

  await describeIt();
  await screen.findByRole("heading", { name: "Here's my plan" });
  await userEvent.click(screen.getByRole("checkbox", { name: /Top films/ }));
  await press("Back");
  expect(await box()).toHaveValue(REQUEST);
  await press("Plan it");

  expect(await screen.findByRole("checkbox", { name: /Top films/ })).not.toBeChecked();
  expect(await bodies(requests, "/plan")).toHaveLength(1);
});

test("one more chart plans again with it, and unticked charts stay unticked", async () => {
  const more = { ...PLAN, charts: [...PLAN.charts, chart("Top customers", "table")] };
  const { requests } = start({
    [PLANNING]: [asForm, asPlan, refused, { status: 200, body: { kind: "plan", form: null, plan: more } }],
  });

  await describeIt();
  await press("Continue");
  await userEvent.click(await screen.findByRole("checkbox", { name: /Top films/ }));
  await userEvent.type(screen.getByLabelText("Add a chart"), "top customers");
  await press("Plan again with it");
  expect(await screen.findByRole("alert")).toHaveTextContent("used its questions");
  expect(screen.getByLabelText("Add a chart")).toHaveValue("top customers");
  await press("Try again");

  expect(await screen.findByRole("checkbox", { name: /Top customers/ })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /Top films/ })).not.toBeChecked();
  const sent = await bodies(requests, "/plan");
  expect(sent[3]).toEqual(sent[2]);
  expect(sent[3]).toMatchObject({
    request: `${REQUEST}\nAlso add this chart: top customers`,
    skip_questions: true,
    answers: [{ answer: "Last 12 months" }, { answer: "Payments received" }],
  });
});

test("Cancel aborts the plan and keeps the request", async () => {
  start({});
  const api = globalThis.fetch;
  // The request, not only its signal: Node cuts the signal off once the request is collected.
  let sent: Request | undefined;
  vi.stubGlobal("fetch", (request: Request) => {
    if (!request.url.endsWith("/plan")) {
      return api(request);
    }
    sent = request;
    return new Promise<Response>(() => undefined);
  });

  await describeIt();
  expect(await screen.findByRole("heading", { name: "Planning your dashboard" })).toHaveFocus();
  await press("Cancel");

  expect(sent?.signal.aborted).toBe(true);
  expect(await box()).toHaveValue(REQUEST);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("an error shows what the API says, keeps the input and can be tried again", async () => {
  start({ [PLANNING]: [refused, asForm] });

  await describeIt();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("this workspace has used its questions for today");
  expect(alert).toHaveTextContent("The budget resets at midnight UTC.");
  expect(await box()).toHaveValue(REQUEST);
  await press("Try again");

  expect(await screen.findByRole("heading", { name: "A few quick questions" })).toBeInTheDocument();
});

test("a failed build keeps the plan and its changes", async () => {
  start({ [PLANNING]: asPlan, "POST /v1/dashboards": refused });

  await describeIt();
  await userEvent.click(await screen.findByRole("checkbox", { name: /Top films/ }));
  await press("Build 2 charts");

  expect(await screen.findByRole("alert")).toHaveTextContent("used its questions");
  expect(screen.getByRole("checkbox", { name: /Top films/ })).not.toBeChecked();
  expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
});

test("an admin can save an answer to the glossary; a failure there doesn't stop the plan", async () => {
  const { requests } = start({ [PLANNING]: [asForm, asPlan] }, "admin");

  await describeIt();
  const save = await screen.findByRole("checkbox", { name: "Save as what “revenue” means in the glossary" });
  expect(save).not.toBeChecked();
  await userEvent.click(save);
  await press("Continue");

  // Nothing is stubbed for the glossary, so the API answers 404.
  expect(await screen.findByText("“revenue” wasn't saved in the glossary")).toBeInTheDocument();
  expect(await screen.findByRole("heading", { name: "Here's my plan" })).toBeInTheDocument();
  expect(await bodies(requests, "/glossary")).toEqual([
    { term: "revenue", definition: "What counts as revenue? Payments received" },
  ]);
});

test("others aren't offered the glossary", async () => {
  start({ [PLANNING]: asForm });

  await describeIt();

  await screen.findByRole("group", { name: "What counts as revenue?" });
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
});
