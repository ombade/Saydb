import { Outlet } from "react-router";

import { DemoBanner } from "@/components/DemoBanner";
import { usePinned } from "@/shell/pinned";
import { Sidebar } from "@/shell/Sidebar";
import { TopBar } from "@/shell/TopBar";

/** The frame around every signed-in page. Pages use the full width and narrow themselves. */
export function AppShell() {
  const [pinned, togglePin] = usePinned();
  return (
    <div className="flex min-h-screen">
      <a
        href="#content"
        className="sr-only z-50 rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to the page
      </a>
      <Sidebar pinned={pinned} onTogglePin={togglePin} />
      <div className="flex min-w-0 flex-1 flex-col">
        <DemoBanner />
        <TopBar />
        <main id="content" tabIndex={-1} className="mx-auto w-full max-w-[110rem] flex-1 px-4 py-6 outline-none md:px-8 md:py-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
