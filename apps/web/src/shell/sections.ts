import {
  ChartColumn,
  Database,
  History,
  LayoutDashboard,
  type LucideIcon,
  ShieldCheck,
  Users,
} from "lucide-react";

export interface Section {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Whether a path belongs to this section; a connection's pages count as Connections. */
  matches: (path: string) => boolean;
}

const under = (prefix: string) => (path: string) => path.startsWith(prefix);

export const SECTIONS: Section[] = [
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
  { to: "/settings/members", label: "Members", icon: Users, matches: under("/settings/members") },
  { to: "/usage", label: "Usage", icon: ChartColumn, matches: under("/usage") },
  { to: "/audit", label: "Audit", icon: History, matches: under("/audit") },
];
