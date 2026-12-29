import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test } from "vitest";

import { keepInvite, keptInvite } from "@/auth/invite";
import { inviteLink } from "@/members/Invites";
import { renderAt, stubApi } from "@/test/render";

const ANA = { user_id: "u-ana", tenant_id: "t1", role: "admin", memberships: [] };
const MEMBERS = [
  { user_id: "u-ana", name: "Ana", role: "admin", joined_at: "2026-12-20T10:00:00Z" },
  { user_id: "u-ben", name: "Ben", role: "analyst", joined_at: "2026-12-22T10:00:00Z" },
];
const TOKEN = "11111111-2222-3333-4444-555555555555.secret";

afterEach(() => {
  window.sessionStorage.clear();
});

function membersPage() {
  return {
    "GET /v1/me": { status: 200, body: ANA },
    "GET /v1/members": { status: 200, body: MEMBERS },
    "GET /v1/invites": { status: 200, body: [] },
    "GET /v1/connections": { status: 200, body: [] },
  };
}

test("the invite link carries the token after #", () => {
  expect(inviteLink(TOKEN, "https://dbsay.example")).toBe(`https://dbsay.example/join#${TOKEN}`);
});

test("an admin changes a member's role", async () => {
  const requests = stubApi({
    ...membersPage(),
    "PATCH /v1/members/u-ben": { status: 200, body: { ...MEMBERS[1], role: "admin" } },
  });
  renderAt("/settings/members");

  const row = await screen.findByRole("row", { name: "Ben" });
  await userEvent.click(within(row).getByRole("button", { name: "Actions for Ben" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Make admin" }));

  await waitFor(() => {
    expect(requests.some((request) => request.method === "PATCH")).toBe(true);
  });
  expect(await requests.find((request) => request.method === "PATCH")?.json()).toEqual({
    role: "admin",
  });
});

test("removing a member asks once more before it happens", async () => {
  const requests = stubApi({
    ...membersPage(),
    "DELETE /v1/members/u-ben": { status: 204 },
  });
  renderAt("/settings/members");

  const row = await screen.findByRole("row", { name: "Ben" });
  await userEvent.click(within(row).getByRole("button", { name: "Actions for Ben" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Remove…" }));
  expect(requests.some((request) => request.method === "DELETE")).toBe(false);
  await userEvent.click(within(row).getByRole("button", { name: "Remove Ben" }));

  await waitFor(() => {
    expect(requests.some((request) => request.method === "DELETE")).toBe(true);
  });
});

test("a new invite shows its link once", async () => {
  stubApi({
    ...membersPage(),
    "POST /v1/invites": {
      status: 201,
      body: {
        id: "i1",
        role: "analyst",
        created_by: "u-ana",
        created_at: "2026-12-23T10:00:00Z",
        expires_at: "2026-12-30T10:00:00Z",
        token: TOKEN,
      },
    },
  });
  renderAt("/settings/members");

  await userEvent.click(await screen.findByRole("button", { name: "Create invite link" }));

  expect(await screen.findByLabelText("Invite link for an analyst")).toHaveValue(
    `${window.location.origin}/join#${TOKEN}`,
  );
});

test("an analyst can't manage members", async () => {
  stubApi({ "GET /v1/me": { status: 200, body: { ...ANA, role: "analyst" } } });
  renderAt("/settings/members");

  expect(await screen.findByText("Only admins manage members.")).toBeInTheDocument();
});

test("joining sends the kept token, forgets it, and goes to the workspace", async () => {
  keepInvite(TOKEN);
  const requests = stubApi({
    "GET /v1/me": { status: 200, body: ANA },
    "POST /v1/invites/accept": {
      status: 200,
      body: { tenant_id: "t2", tenant_name: "Ana's workspace", role: "analyst" },
    },
    "GET /v1/connections": { status: 200, body: [] },
  });
  const router = renderAt("/join");

  await userEvent.click(await screen.findByRole("button", { name: "Join workspace" }));

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/");
  });
  const accepted = requests.find((request) => request.url.endsWith("/invites/accept"));
  expect(await accepted?.json()).toEqual({ token: TOKEN });
  expect(keptInvite()).toBeNull();
});

test("a signed-out person keeps the invite while they sign in", async () => {
  keepInvite(TOKEN);
  stubApi({ "GET /v1/me": { status: 401, body: { error: { code: "unauthenticated" } } } });
  renderAt("/join");

  expect(await screen.findByText("Sign in first. You'll come back here to join.")).toBeInTheDocument();
  expect(keptInvite()).toBe(TOKEN);
});
