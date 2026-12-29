/** A few numbers between 0 and 1 that are always the same for one id. */
function numbersFor(id: string, count: number): number[] {
  let state = 7;
  for (const character of id) {
    state = (state * 31 + character.charCodeAt(0)) % 233_280;
  }
  return Array.from({ length: count }, () => {
    state = (state * 9_301 + 49_297) % 233_280;
    return state / 233_280;
  });
}

const tile = "fill-[oklch(0.72_0.15_var(--hue)/0.12)]";
const solid = "fill-[oklch(0.68_0.15_var(--hue)/0.75)]";
const soft = "fill-[oklch(0.68_0.15_var(--hue)/0.35)]";

/** A made-up little dashboard, so cards are easy to tell apart. It shows no data. */
export function CardPicture({ id }: { id: string }) {
  const [pick = 0, turn = 0, ...heights] = numbersFor(id, 10);
  const picture = (
    <g>
      <rect className={tile} width="146" height="84" rx="10" />
      {pick < 0.5 ? <Bars heights={heights} /> : <Hills heights={heights} />}
    </g>
  );
  const around = 2 * Math.PI * 17;
  const small = (
    <g>
      <rect className={tile} width="82" height="50" rx="10" />
      <circle className="fill-none stroke-[oklch(0.68_0.15_var(--hue)/0.3)]" cx="41" cy="25" r="17" strokeWidth="7" />
      <circle
        className="origin-center fill-none stroke-[oklch(0.68_0.15_var(--hue)/0.85)] transition-transform duration-500 [transform-box:fill-box] group-hover:rotate-90"
        cx="41"
        cy="25"
        r="17"
        strokeWidth="7"
        strokeLinecap="round"
        strokeDasharray={`${around * (0.3 + turn * 0.4)} ${around}`}
      />
      <rect className={tile} y="56" width="82" height="28" rx="10" />
      <rect className={solid} x="12" y="64" width={20 + turn * 26} height="5" rx="2.5" />
      <rect className={soft} x="12" y="73" width={18 + pick * 38} height="4" rx="2" />
    </g>
  );
  const bigFirst = turn < 0.5;
  return (
    <svg viewBox="0 0 234 84" aria-hidden className="w-full">
      <g transform={bigFirst ? undefined : "translate(88 0)"}>{picture}</g>
      <g transform={bigFirst ? "translate(152 0)" : undefined}>{small}</g>
    </svg>
  );
}

function Bars({ heights }: { heights: number[] }) {
  return heights.slice(0, 7).map((height, index) => (
    <rect
      key={index}
      className={`${index % 3 === 0 ? solid : soft} origin-bottom transition-transform duration-300 [transform-box:fill-box] group-hover:scale-y-115`}
      style={{ transitionDelay: `${index * 25}ms` }}
      x={14 + index * 17.5}
      y={72 - 14 - height * 36}
      width="11"
      height={14 + height * 36}
      rx="3"
    />
  ));
}

function Hills({ heights }: { heights: number[] }) {
  const points = heights.slice(0, 6).map((height, index) => ({ x: 14 + index * 23.6, y: 60 - height * 42 }));
  const line = points
    .map(({ x, y }, index) => {
      const before = points[index - 1];
      return before ? `C${before.x + 12} ${before.y} ${x - 12} ${y} ${x} ${y}` : `M${x} ${y}`;
    })
    .join("");
  return (
    <g className="origin-bottom transition-transform duration-300 [transform-box:fill-box] group-hover:scale-y-110">
      <path className={soft} d={`${line}V72H14Z`} />
      <path className="fill-none stroke-[oklch(0.68_0.15_var(--hue)/0.85)]" d={line} strokeWidth="3" strokeLinecap="round" />
    </g>
  );
}
