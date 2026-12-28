import { NavLink, Outlet, useNavigate } from "react-router";

import { DemoBanner } from "@/components/DemoBanner";
import { Button } from "@/components/ui/button";
import { useMe, useSignOut } from "@/auth/session";
import { cn } from "@/lib/utils";
import { ThemeSwitch } from "@/theme/ThemeSwitch";

const SECTIONS = [
  { to: "/", label: "Connections", end: true },
  { to: "/approvals", label: "Approvals", end: false },
  { to: "/settings/members", label: "Members", end: false },
  { to: "/usage", label: "Usage", end: false },
  { to: "/audit", label: "Audit", end: false },
] as const;

export function AppShell() {
  const me = useMe();
  const signOut = useSignOut();
  const navigate = useNavigate();
  return (
    <div className="min-h-screen">
      <DemoBanner />
      <header className="border-b border-border">
        <div className="mx-auto flex max-w-6xl items-center gap-6 px-6 py-3">
          <span className="font-semibold">dbsay</span>
          <nav aria-label="Main" className="flex gap-1">
            {SECTIONS.map((section) => (
              <NavLink
                key={section.to}
                to={section.to}
                end={section.end}
                className={({ isActive }) =>
                  cn(
                    "rounded-md px-3 py-1.5 text-sm",
                    isActive ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted",
                  )
                }
              >
                {section.label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-3 text-sm text-muted-foreground">
            {me.data ? <span>{me.data.role}</span> : null}
            <ThemeSwitch />
            <Button
              variant="ghost"
              size="sm"
              disabled={signOut.isPending}
              onClick={() => {
                signOut.mutate(undefined, {
                  onSuccess: () => {
                    void navigate("/login");
                  },
                });
              }}
            >
              Sign out
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-6 py-8">
        <Outlet />
      </main>
    </div>
  );
}
