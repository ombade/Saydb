/** Whether the system asks for less movement. The CSS side is in index.css. */
export function prefersStill(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

const COLOURS = ["var(--primary)", "var(--fun-pink)", "var(--fun-yellow)", "var(--fun-violet)"];
const PIECES = 18;

/** A small burst of confetti from the middle of `source`. Only for good news. */
export function celebrate(source: Element): void {
  if (prefersStill() || !("animate" in source)) {
    return;
  }
  const box = source.getBoundingClientRect();
  for (let piece = 0; piece < PIECES; piece += 1) {
    const dot = document.createElement("span");
    dot.setAttribute("aria-hidden", "true");
    dot.className = "pointer-events-none fixed z-50 size-2 rounded-[2px]";
    dot.style.left = `${box.left + box.width / 2}px`;
    dot.style.top = `${box.top + box.height / 2}px`;
    dot.style.background = COLOURS[piece % COLOURS.length] ?? "";
    document.body.append(dot);
    const angle = (piece / PIECES) * 2 * Math.PI;
    const reach = 50 + (piece % 4) * 18;
    const x = Math.cos(angle) * reach;
    const y = Math.sin(angle) * reach - 40;
    const flight = dot.animate(
      [
        { transform: "translate(0, 0)", opacity: 1 },
        { transform: `translate(${x}px, ${y}px) rotate(200deg)`, opacity: 1, offset: 0.6 },
        { transform: `translate(${x * 1.2}px, ${y + 80}px) rotate(420deg)`, opacity: 0 },
      ],
      { duration: 900, easing: "cubic-bezier(0.2, 0.7, 0.4, 1)" },
    );
    flight.onfinish = () => {
      dot.remove();
    };
  }
}
