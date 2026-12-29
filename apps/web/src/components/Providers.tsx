import { Outlet } from "react-router";

import { ToastProvider } from "@/components/ui/toast";
import { TooltipProvider } from "@/components/ui/tooltip";

/** The root route: what every page needs around it. */
export function Providers() {
  return (
    <TooltipProvider delayDuration={300}>
      <ToastProvider>
        <Outlet />
      </ToastProvider>
    </TooltipProvider>
  );
}
