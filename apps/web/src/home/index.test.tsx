import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";

import { EXAMPLES } from "@/home/examples";
import { renderAt, stubApi } from "@/test/render";

const SIGNED_OUT = {
  status: 401,
  body: { error: { code: "unauthenticated", message: "sign in", details: {}, trace_id: null } },
};

test("someone signed out sees the index page at /, which ends with the SDK", async () => {
  stubApi({ "GET /v1/me": SIGNED_OUT });
  const router = renderAt("/");

  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("Ask your database");
  expect(router.state.location.pathname).toBe("/");
  expect(screen.getByRole("link", { name: /Sign in with GitHub/ })).toHaveAttribute(
    "href",
    "/api/v1/auth/github/start",
  );
  const sections = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
  expect(sections.at(-1)).toMatch(/SDK/);
  expect(screen.getByText('pip install "dbsay[cli]"')).toBeInTheDocument();
});

test("a visitor picks another question and sees its SQL and rows", async () => {
  stubApi({ "GET /v1/me": SIGNED_OUT });
  renderAt("/");

  const example = await screen.findByRole("region", { name: "Example" });
  const other = EXAMPLES[2]?.question ?? "";
  await userEvent.click(within(example).getByRole("button", { name: other }));
  expect(within(example).getByRole("button", { name: other })).toHaveAttribute("aria-pressed", "true");
  expect(within(example).getByRole("cell", { name: "BUCKET BROTHERHOOD" })).toBeInTheDocument();
});

test("the public demo invites people to try it", async () => {
  stubApi({
    "GET /v1/me": SIGNED_OUT,
    "GET /v1/info": {
      status: 200,
      body: { mode: "demo", connect_own_database: false, sample_name: "Pagila", try_these: [] },
    },
  });
  renderAt("/");
  expect(await screen.findByRole("link", { name: /Try the demo/ })).toBeInTheDocument();
});
