import { cn } from "@/lib/utils";
import { hueFor } from "@/play/hue";

/** The first letters of a name on its own colour. Decoration: the name is always beside it. */
export function Avatar({ name, className }: { name: string; className?: string }) {
  const letters = name
    .split(/[\s._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word.charAt(0).toUpperCase())
    .join("");
  return (
    <span
      aria-hidden
      className={cn(
        "inline-flex size-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white select-none",
        className,
      )}
      style={{ backgroundColor: `oklch(0.5 0.13 ${hueFor(name)})` }}
    >
      {letters || "?"}
    </span>
  );
}
