import type { RouteObject } from "react-router";

import { AppShell } from "@/components/AppShell";
import { RequireSignIn } from "@/components/RequireSignIn";
import { ConnectionsPage } from "@/pages/ConnectionsPage";
import { LoginPage } from "@/pages/LoginPage";
import { PendingPage } from "@/pages/PendingPage";

export const routes: RouteObject[] = [
  { path: "/login", element: <LoginPage /> },
  {
    element: (
      <RequireSignIn>
        <AppShell />
      </RequireSignIn>
    ),
    children: [
      { index: true, element: <ConnectionsPage /> },
      { path: "approvals", element: <PendingPage title="Approvals" /> },
      { path: "settings/members", element: <PendingPage title="Members" /> },
      { path: "usage", element: <PendingPage title="Usage" /> },
      { path: "*", element: <PendingPage title="Not found" /> },
    ],
  },
];
