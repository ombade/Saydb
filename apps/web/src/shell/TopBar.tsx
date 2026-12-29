import { LogOut } from "lucide-react";
import { useNavigate } from "react-router";

import { useMe, useSignOut } from "@/auth/session";
import { Badge } from "@/components/ui/badge";
import { IconButton } from "@/components/ui/icon-button";
import { CommandMenu } from "@/shell/CommandMenu";
import { ConnectionSwitcher } from "@/shell/ConnectionSwitcher";
import { PhoneMenu } from "@/shell/PhoneMenu";
import { ThemeSwitch } from "@/theme/ThemeSwitch";

export function TopBar() {
  const me = useMe();
  const signOut = useSignOut();
  const navigate = useNavigate();
  return (
    <header className="sticky top-0 z-20 flex h-14 items-center gap-2 border-b border-border bg-background/90 px-4 backdrop-blur md:px-6">
      <PhoneMenu />
      <ConnectionSwitcher />
      <div className="ml-auto flex items-center gap-2">
        <CommandMenu />
        {me.data ? <Badge>{me.data.role}</Badge> : null}
        <ThemeSwitch />
        <IconButton
          label="Sign out"
          loading={signOut.isPending}
          onClick={() => {
            signOut.mutate(undefined, {
              onSuccess: () => {
                void navigate("/login");
              },
            });
          }}
        >
          <LogOut />
        </IconButton>
      </div>
    </header>
  );
}
