import * as Menu from "@radix-ui/react-dropdown-menu";
import { Check, ChevronRight, Ellipsis, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { usePageRoot } from "@/dashboards/page/PageRoot";
import { cn } from "@/lib/utils";

const PANEL =
  "z-50 min-w-48 animate-enter rounded-lg border border-border bg-popover p-1 text-sm shadow-lg";
const ITEM =
  "flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 outline-none data-highlighted:bg-muted data-disabled:pointer-events-none data-disabled:opacity-50";

/** Named as they look, in the order of the palette in index.css. */
const COLOURS = ["Blue", "Orange", "Teal", "Yellow", "Pink", "Green", "Violet", "Red"];

/** A button with three dots and what it opens. */
export function OptionsMenu({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: ReactNode;
}) {
  const root = usePageRoot();
  return (
    <Menu.Root>
      <Menu.Trigger asChild>
        <Button variant="ghost" size="icon" aria-label={label} className={className}>
          <Ellipsis />
        </Button>
      </Menu.Trigger>
      <Menu.Portal container={root}>
        <Menu.Content align="end" collisionPadding={8} className={PANEL}>
          {children}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}

export function MenuItem({
  Icon,
  danger = false,
  disabled = false,
  onSelect,
  children,
}: {
  Icon: LucideIcon;
  danger?: boolean;
  disabled?: boolean;
  onSelect: () => void;
  children: ReactNode;
}) {
  return (
    <Menu.Item
      disabled={disabled}
      onSelect={onSelect}
      className={cn(ITEM, danger && "text-destructive data-highlighted:bg-destructive/10")}
    >
      <Icon aria-hidden className="size-3.5" />
      {children}
    </Menu.Item>
  );
}

export function SubMenu({
  Icon,
  label,
  children,
}: {
  Icon: LucideIcon;
  label: string;
  children: ReactNode;
}) {
  const root = usePageRoot();
  return (
    <Menu.Sub>
      <Menu.SubTrigger className={cn(ITEM, "data-[state=open]:bg-muted")}>
        <Icon aria-hidden className="size-3.5" />
        {label}
        <ChevronRight aria-hidden className="ml-auto size-3.5" />
      </Menu.SubTrigger>
      <Menu.Portal container={root}>
        <Menu.SubContent collisionPadding={8} className={PANEL}>
          {children}
        </Menu.SubContent>
      </Menu.Portal>
    </Menu.Sub>
  );
}

/** The palette, by name as well as by swatch. Colours are numbered from 1. */
export function ColourItems({ chosen, onChoose }: { chosen: number; onChoose: (colour: number) => void }) {
  return (
    <Menu.RadioGroup
      value={String(chosen)}
      onValueChange={(value) => {
        onChoose(Number(value));
      }}
    >
      {COLOURS.map((name, index) => (
        <Menu.RadioItem key={name} value={String(index + 1)} className={ITEM}>
          <span
            aria-hidden
            className="size-3.5 rounded-full"
            style={{ backgroundColor: `var(--chart-${index + 1})` }}
          />
          {name}
          <Menu.ItemIndicator className="ml-auto">
            <Check aria-hidden className="size-3.5" />
          </Menu.ItemIndicator>
        </Menu.RadioItem>
      ))}
    </Menu.RadioGroup>
  );
}

export function MenuLine() {
  return <Menu.Separator className="my-1 h-px bg-border" />;
}
