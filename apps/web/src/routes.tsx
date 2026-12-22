import type { RouteObject } from "react-router";

import { AppShell } from "@/components/AppShell";
import { RequireSignIn } from "@/components/RequireSignIn";
import { ConnectionLayout } from "@/pages/ConnectionLayout";
import { ConnectionsPage } from "@/pages/ConnectionsPage";
import { LoginPage } from "@/pages/LoginPage";
import { NewConnectionPage } from "@/pages/NewConnectionPage";
import { PendingPage } from "@/pages/PendingPage";
import { SchemaPage } from "@/pages/SchemaPage";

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
      { path: "connections/new", element: <NewConnectionPage /> },
      {
        path: "c/:connectionId",
        element: <ConnectionLayout />,
        children: [
          { index: true, element: <PendingPage title="Ask" /> },
          { path: "schema", element: <SchemaPage /> },
          { path: "glossary", element: <PendingPage title="Glossary" /> },
        ],
      },
      { path: "approvals", element: <PendingPage title="Approvals" /> },
      { path: "settings/members", element: <PendingPage title="Members" /> },
      { path: "usage", element: <PendingPage title="Usage" /> },
      { path: "*", element: <PendingPage title="Not found" /> },
    ],
  },
];
