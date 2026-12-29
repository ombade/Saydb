import { GripVertical } from "lucide-react";
import type { KeyboardEvent, PointerEvent } from "react";

type Start = (event: globalThis.PointerEvent, handle: HTMLElement) => void;

/** Only the main mouse button, a finger or a pen starts a drag. */
function onDown(start: Start) {
  return (event: PointerEvent<HTMLButtonElement>) => {
    if (event.button === 0 && event.isPrimary) {
      start(event.nativeEvent, event.currentTarget);
    }
  };
}

/** Calls `act` for the keys it knows and keeps them from scrolling the page. */
function onKey<Step>(steps: Record<string, Step>, act: (step: Step) => void) {
  return (event: KeyboardEvent) => {
    const step = steps[event.key];
    if (step !== undefined && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      act(step);
    }
  };
}

const MOVES = {
  ArrowLeft: -1,
  ArrowUp: -1,
  ArrowRight: 1,
  ArrowDown: 1,
  Home: Number.NEGATIVE_INFINITY,
  End: Number.POSITIVE_INFINITY,
};

export function MoveHandle({
  title,
  hintId,
  onStart,
  onStep,
}: {
  title: string;
  hintId: string;
  onStart: Start;
  onStep: (step: number) => void;
}) {
  return (
    <button
      type="button"
      aria-label={`Move ${title}`}
      aria-describedby={hintId}
      className="-ml-1.5 grid size-7 shrink-0 cursor-grab touch-none place-items-center rounded-md text-muted-foreground outline-none select-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring active:cursor-grabbing print:hidden"
      onPointerDown={onDown(onStart)}
      onKeyDown={onKey(MOVES, onStep)}
    >
      <GripVertical aria-hidden className="size-4" />
    </button>
  );
}

const SIZES = {
  ArrowLeft: { width: -1, height: 0 },
  ArrowRight: { width: 1, height: 0 },
  ArrowUp: { width: 0, height: -1 },
  ArrowDown: { width: 0, height: 1 },
};

export function ResizeHandle({
  title,
  hintId,
  onStart,
  onStep,
}: {
  title: string;
  hintId: string;
  onStart: Start;
  onStep: (step: { width: number; height: number }) => void;
}) {
  return (
    <button
      type="button"
      aria-label={`Resize ${title}`}
      aria-describedby={hintId}
      className="absolute right-0 bottom-0 z-10 grid size-6 cursor-nwse-resize touch-none place-items-end rounded-br-xl rounded-tl-lg p-1.5 text-muted-foreground opacity-60 outline-none select-none group-hover/slot:opacity-100 hover:text-foreground focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring print:hidden"
      onPointerDown={onDown(onStart)}
      onKeyDown={onKey(SIZES, onStep)}
    >
      <svg aria-hidden viewBox="0 0 8 8" className="size-2">
        <path d="M7.500 1.500v6h-6" fill="none" stroke="currentColor" strokeWidth="1.500" />
      </svg>
    </button>
  );
}
