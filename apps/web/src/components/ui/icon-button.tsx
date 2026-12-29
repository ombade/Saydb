import type { ComponentProps } from "react";

import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/tooltip";

/** A button that shows only an icon. `label` is its name for screen readers and its tooltip. */
export function IconButton({
  label,
  variant = "ghost",
  ...props
}: Omit<ComponentProps<typeof Button>, "size" | "asChild" | "aria-label"> & { label: string }) {
  return (
    <Tooltip text={label}>
      <Button type="button" variant={variant} size="icon" aria-label={label} {...props} />
    </Tooltip>
  );
}
