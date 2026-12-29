import { type Box, dropAt, type Drop, lengthOf, tracksIn } from "@/dashboards/page/layout";
import { MAX_HEIGHT, MIN_WIDTH } from "@/dashboards/page/contents";
import { prefersStill } from "@/play/motion";

const SETTLE_MS = 260;
const EDGE = 80; // px from the top and bottom of the window where dragging scrolls the page
const COLUMNS = 12;

export type Positions = Map<string, { left: number; top: number }>;

function slots(grid: HTMLElement): HTMLElement[] {
  return [...grid.querySelectorAll<HTMLElement>("[data-slot-of]")];
}

const idOf = (slot: HTMLElement) => slot.dataset.slotOf ?? "";
const cardOf = (slot: HTMLElement) => slot.querySelector<HTMLElement>("[data-card]");

function boxes(grid: HTMLElement): Box[] {
  return slots(grid).map((slot) => ({
    id: idOf(slot),
    left: slot.offsetLeft,
    top: slot.offsetTop,
    width: slot.offsetWidth,
    height: slot.offsetHeight,
  }));
}

/** On a phone the cards are in one column, so widths don't count there. */
function isStacked(grid: HTMLElement): boolean {
  return getComputedStyle(grid).gridTemplateColumns.split(" ").length < COLUMNS;
}

/** Where every card is drawn now, also in the middle of a drag or an animation. */
export function positions(grid: HTMLElement): Positions {
  const origin = grid.getBoundingClientRect();
  const found: Positions = new Map();
  for (const slot of slots(grid)) {
    const box = (cardOf(slot) ?? slot).getBoundingClientRect();
    found.set(idOf(slot), { left: box.left - origin.left, top: box.top - origin.top });
  }
  return found;
}

/** Slides every card from where it was to where it is now. New ones fade in. */
export function settle(grid: HTMLElement, from: Positions): void {
  if (prefersStill()) {
    return;
  }
  for (const slot of slots(grid)) {
    const card = cardOf(slot);
    if (!card || !("animate" in card)) {
      continue;
    }
    const old = from.get(idOf(slot));
    card.getAnimations().forEach((animation) => {
      animation.cancel();
    });
    const timing = { duration: SETTLE_MS, easing: "cubic-bezier(0.2, 0.9, 0.3, 1.1)" };
    if (!old) {
      card.animate([{ opacity: 0, transform: "scale(0.96)" }, { opacity: 1, transform: "none" }], timing);
      continue;
    }
    const x = old.left - slot.offsetLeft;
    const y = old.top - slot.offsetTop;
    if (Math.abs(x) > 1 || Math.abs(y) > 1) {
      card.animate([{ transform: `translate(${x}px, ${y}px)` }, { transform: "none" }], timing);
    }
  }
}

/** Follows the pointer until it is released, or until Escape or the browser ends it. The
 * listeners sit on the handle, which has captured the pointer, so touch works the same way. */
function follow(
  start: PointerEvent,
  handle: HTMLElement,
  { onMove, onEnd }: { onMove: (x: number, y: number) => void; onEnd: (kept: boolean) => void },
): void {
  const listening = new AbortController();
  const { signal } = listening;
  const scroller = document.fullscreenElement ?? document.scrollingElement;
  let [x, y] = [start.clientX, start.clientY];
  const end = (kept: boolean) => {
    if (!signal.aborted) {
      listening.abort();
      onEnd(kept);
    }
  };
  const scroll = () => {
    if (signal.aborted) {
      return;
    }
    if (!handle.isConnected) {
      end(false);
      return;
    }
    const over = Math.min(y - EDGE, 0) + Math.max(y - window.innerHeight + EDGE, 0);
    if (over !== 0) {
      scroller?.scrollBy(0, over / 6);
      onMove(x, y);
    }
    requestAnimationFrame(scroll);
  };
  handle.setPointerCapture(start.pointerId);
  handle.addEventListener(
    "pointermove",
    (event) => {
      [x, y] = [event.clientX, event.clientY];
      onMove(x, y);
    },
    { signal },
  );
  handle.addEventListener("pointerup", () => { end(true); }, { signal });
  handle.addEventListener("lostpointercapture", () => { end(false); }, { signal });
  window.addEventListener(
    "keydown",
    (event) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        end(false);
      }
    },
    { signal, capture: true },
  );
  requestAnimationFrame(scroll);
}

/** Drags a card. The others stay where they are until it is dropped, so what is under the
 * pointer doesn't change while aiming; `onDrop` says where it would land. */
export function startMove(
  start: PointerEvent,
  handle: HTMLElement,
  grid: HTMLElement,
  id: string,
  { onDrop, onEnd }: { onDrop: (drop: Drop | null) => void; onEnd: (drop: Drop | null, drawn: Positions) => void },
): void {
  const all = boxes(grid);
  const card = slots(grid).filter((slot) => idOf(slot) === id).map(cardOf)[0];
  if (!card) {
    return;
  }
  const stacked = isStacked(grid);
  const inGrid = (x: number, y: number) => {
    const origin = grid.getBoundingClientRect();
    return { x: x - origin.left, y: y - origin.top };
  };
  const from = inGrid(start.clientX, start.clientY);
  let drop: Drop | null = null;
  follow(start, handle, {
    onMove: (x, y) => {
      const point = inGrid(x, y);
      card.style.transform = `translate(${point.x - from.x}px, ${point.y - from.y}px)`;
      const next = dropAt(all, id, point, stacked);
      if (next?.beside !== drop?.beside || next?.after !== drop?.after) {
        drop = next;
        onDrop(next);
      }
    },
    onEnd: (kept) => {
      const lifted = positions(grid);
      card.style.transform = "";
      onEnd(kept ? drop : null, lifted);
      if (!kept || !drop) {
        settle(grid, lifted);
      }
    },
  });
}

/** A size being tried out, with the outline to draw for it. */
export interface Trial {
  id: string;
  width: number;
  height: number;
  outline: { width: number; height: number };
}

/** Resizes from the bottom right corner. The card changes on release; until then an outline
 * shows the size, because a wider card can jump to the next row. */
export function startResize(
  start: PointerEvent,
  handle: HTMLElement,
  grid: HTMLElement,
  chart: { id: string; width: number; height: number },
  { onTry, onEnd }: { onTry: (trial: Trial) => void; onEnd: (trial: Trial | null) => void },
): void {
  const slot = slots(grid).find((item) => idOf(item) === chart.id);
  if (!slot) {
    return;
  }
  const style = getComputedStyle(grid);
  const gap = Number.parseFloat(style.columnGap) || 0;
  const stacked = isStacked(grid);
  const column = (grid.clientWidth - gap * (COLUMNS - 1)) / COLUMNS;
  const row = (slot.offsetHeight + gap) / chart.height - gap;
  const free = COLUMNS - Math.round(slot.offsetLeft / (column + gap));
  const scrolledFrom = grid.getBoundingClientRect().top;
  let trial: Trial | null = null;
  follow(start, handle, {
    onMove: (x, y) => {
      const scrolled = scrolledFrom - grid.getBoundingClientRect().top;
      const wide = slot.offsetWidth + x - start.clientX;
      const high = slot.offsetHeight + y - start.clientY + scrolled;
      const width = stacked
        ? chart.width
        : Math.min(free, Math.max(MIN_WIDTH, tracksIn(wide, column, gap)));
      const height = Math.min(MAX_HEIGHT, Math.max(1, tracksIn(high, row, gap)));
      if (trial?.width === width && trial.height === height) {
        return;
      }
      trial = {
        id: chart.id,
        width,
        height,
        outline: {
          width: stacked ? slot.offsetWidth : lengthOf(width, column, gap),
          height: lengthOf(height, row, gap),
        },
      };
      onTry(trial);
    },
    onEnd: (kept) => {
      onEnd(kept ? trial : null);
    },
  });
}
