import { type ReactNode, useEffect, useRef } from "react";

import { Mascot, type Mood } from "@/play/Mascot";

/** The top of a step. It takes the focus when the step changes, or the focus would be lost with
 * the button that was pressed. */
export function StepHeading({
  title,
  mood = "idle",
  takeFocus,
  children,
}: {
  title: string;
  mood?: Mood;
  takeFocus: boolean;
  children?: ReactNode;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (takeFocus) {
      heading.current?.focus();
    }
  }, [takeFocus]);
  return (
    <div className="flex items-center gap-4 md:gap-5">
      <Mascot mood={mood} className="size-16 md:size-24" />
      <div className="min-w-0">
        <h1
          ref={heading}
          tabIndex={-1}
          className="scroll-mt-36 text-2xl font-semibold tracking-tight outline-none md:text-4xl"
        >
          {title}
        </h1>
        {children ? <div className="mt-1 text-muted-foreground md:text-lg">{children}</div> : null}
      </div>
    </div>
  );
}
