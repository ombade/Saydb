import type { RouteObject } from "react-router";

import { AppShell } from "@/components/AppShell";
import { RequireSignIn } from "@/components/RequireSignIn";
import { AskPage } from "@/pages/AskPage";
import { ConnectionLayout } from "@/pages/ConnectionLayout";
import { ConnectionsPage } from "@/pages/ConnectionsPage";
import { GlossaryPage } from "@/pages/GlossaryPage";
import { LoginPage } from "@/pages/LoginPage";
import { NewConnectionPage } from "@/pages/NewConnectionPage";
import { PendingPage } from "@/pages/PendingPage";
import { SchemaPage } from "@/pages/SchemaPage";
import { TracePage } from "@/pages/TracePage";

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
          { index: true, element: <AskPage /> },
          { path: "schema", element: <SchemaPage /> },
          { path: "glossary", element: <GlossaryPage /> },
        ],
      },
      { path: "traces/:traceId", element: <TracePage /> },
      { path: "approvals", element: <PendingPage title="Approvals" /> },
      { path: "settings/members", element: <PendingPage title="Members" /> },
      { path: "usage", element: <PendingPage title="Usage" /> },
      { path: "*", element: <PendingPage title="Not found" /> },
    ],
  },
];
