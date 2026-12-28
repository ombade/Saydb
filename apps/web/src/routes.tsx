import type { RouteObject } from "react-router";

import { AppShell } from "@/components/AppShell";
import { Providers } from "@/components/Providers";
import { RequireSignIn } from "@/components/RequireSignIn";
import { ApprovalsPage } from "@/pages/ApprovalsPage";
import { AskPage } from "@/pages/AskPage";
import { AuditPage } from "@/pages/AuditPage";
import { ConnectionLayout } from "@/pages/ConnectionLayout";
import { ConnectionsPage } from "@/pages/ConnectionsPage";
import { GlossaryPage } from "@/pages/GlossaryPage";
import { JoinPage } from "@/pages/JoinPage";
import { LoginPage } from "@/pages/LoginPage";
import { MembersPage } from "@/pages/MembersPage";
import { NewConnectionPage } from "@/pages/NewConnectionPage";
import { PendingPage } from "@/pages/PendingPage";
import { SchemaPage } from "@/pages/SchemaPage";
import { TracePage } from "@/pages/TracePage";
import { UsagePage } from "@/pages/UsagePage";

export const routes: RouteObject[] = [
  {
    element: <Providers />,
    children: [
      { path: "/login", element: <LoginPage /> },
      { path: "/join", element: <JoinPage /> },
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
              // Loaded when opened: the editor is a third of the app's code.
              {
                path: "sql",
                lazy: async () => ({ Component: (await import("@/pages/SqlPage")).SqlPage }),
              },
              { path: "schema", element: <SchemaPage /> },
              { path: "glossary", element: <GlossaryPage /> },
            ],
          },
          // Loaded when opened, like the editor: the charts are a large part of the code.
          {
            path: "dashboards",
            lazy: async () => ({
              Component: (await import("@/pages/DashboardsPage")).DashboardsPage,
            }),
          },
          {
            path: "dashboards/:dashboardId",
            lazy: async () => ({
              Component: (await import("@/pages/DashboardPage")).DashboardPage,
            }),
          },
          { path: "traces/:traceId", element: <TracePage /> },
          { path: "approvals", element: <ApprovalsPage /> },
          { path: "settings/members", element: <MembersPage /> },
          { path: "usage", element: <UsagePage /> },
          { path: "audit", element: <AuditPage /> },
          { path: "*", element: <PendingPage title="Not found" /> },
        ],
      },
    ],
  },
];
