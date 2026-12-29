import {
  ChartColumn,
  Database,
  History,
  LayoutDashboard,
  type LucideIcon,
  ShieldCheck,
  Users,
} from "lucide-react";

import { useIsAdmin } from "@/auth/session";

export interface Section {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Whether a path belongs to this section; a connection's pages count as Connections. */
  matches: (path: string) => boolean;
  /** Left out for analysts, who would only be told to ask an admin. */
  adminOnly?: boolean;
}

const under = (prefix: string) => (path: string) => path.startsWith(prefix);

const SECTIONS: Section[] = [
  {
    to: "/",
    label: "Connections",
    icon: Database,
    matches: (path) => path === "/" || path.startsWith("/connections") || path.startsWith("/c/"),
  },
  {
    to: "/dashboards",
    label: "Dashboards",
    icon: LayoutDashboard,
    matches: under("/dashboards"),
  },
  { to: "/approvals", label: "Approvals", icon: ShieldCheck, matches: under("/approvals") },
  { to: "/settings/members", label: "Members", icon: Users, matches: under("/settings/members"), adminOnly: true },
  { to: "/usage", label: "Usage", icon: ChartColumn, matches: under("/usage"), adminOnly: true },
  { to: "/audit", label: "Audit", icon: History, matches: under("/audit"), adminOnly: true },
];

/** The sections this person can use. */
export function useSections(): Section[] {
  const admin = useIsAdmin();
  return SECTIONS.filter((section) => admin || !section.adminOnly);
}
