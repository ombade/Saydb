import { ArrowDown, ArrowRight, ArrowUp } from "lucide-react";
import { useEffect, useState } from "react";

import { type Change, changeFrom } from "@/charts/change";
import { type Format, formatShort, formatValue } from "@/charts/format";
import { textWidth } from "@/charts/text";
import { prefersStill } from "@/play/motion";

const COUNTING = 500;

/** Counts from the figure shown before to the new one. */
function useCountUp(target: number): number {
  const [shown, setShown] = useState(() => (prefersStill() ? target : 0));
  useEffect(() => {
    if (prefersStill()) {
      return undefined;
    }
    let frame = 0;
    let begin: number | null = null;
    let from = 0;
    const tick = (now: number) => {
      begin ??= now;
      const part = Math.min(1, (now - begin) / COUNTING);
      const eased = 1 - (1 - part) ** 3;
      setShown((old) => {
        if (part === 0) {
          from = old;
        }
        return part === 1 ? target : from + (target - from) * eased;
      });
      if (part < 1) {
        frame = requestAnimationFrame(tick);
      }
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [target]);
  return prefersStill() ? target : shown;
}

export function changeWords(change: Change): string {
  const sign = { up: "+", down: "−", same: "" }[change.direction];
  return change.direction === "same" ? "No change vs period before" : `${sign}${change.amount} vs period before`;
}

const SIZES = [56, 48, 40, 34, 28];

/** One large figure. Written short when the card is too narrow for all of it. */
export function NumberChart({
  value,
  before,
  format,
  width,
  height,
}: {
  value: number;
  before: number | null | undefined;
  format: Format;
  width: number;
  height: number;
}) {
  const shown = useCountUp(value);
  const change = changeFrom(before, value, format);
  const full = formatValue(value, format);
  const room = Math.min(height * (change ? 0.55 : 0.8), 56);
  const fits = (text: string) => SIZES.find((size) => size <= room && textWidth(text, size) <= width);
  const size = fits(full);
  const write = size === undefined ? formatShort : formatValue;
  // Whole numbers don't show decimals on the way.
  const counting = Number.isInteger(value) ? Math.round(shown) : shown;
  const Arrow = change ? { up: ArrowUp, down: ArrowDown, same: ArrowRight }[change.direction] : null;
  return (
    <div className="flex h-full flex-col justify-center gap-1">
      <p
        className="leading-tight font-semibold tracking-tight whitespace-nowrap"
        style={{ fontSize: size ?? fits(formatShort(value, format)) ?? 24 }}
      >
        {write(shown === value ? value : counting, format)}
      </p>
      {change && Arrow ? (
        <p className="flex items-center gap-1 text-sm text-muted-foreground">
          <Arrow aria-hidden className="size-4 shrink-0" />
          {changeWords(change)}
        </p>
      ) : null}
    </div>
  );
}
