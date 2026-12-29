import type { ComponentProps } from "react";

import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

/** A card that lifts on hover, with a glow that follows the mouse. */
export function SpotlightCard({ className, ...props }: ComponentProps<typeof Card>) {
  return (
    <Card
      interactive
      onPointerMove={(event) => {
        const box = event.currentTarget.getBoundingClientRect();
        event.currentTarget.style.setProperty("--spot-x", `${event.clientX - box.left}px`);
        event.currentTarget.style.setProperty("--spot-y", `${event.clientY - box.top}px`);
      }}
      className={cn("spotlight", className)}
      {...props}
    />
  );
}
