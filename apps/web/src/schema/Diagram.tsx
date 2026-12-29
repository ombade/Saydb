import { Download, Maximize2, Minus, Plus } from "lucide-react";
import { type KeyboardEvent, type PointerEvent, useEffect, useMemo, useRef, useState } from "react";

import { chartToPng } from "@/charts/png";
import { shorten } from "@/charts/text";
import { IconButton } from "@/components/ui/icon-button";
import { useToast } from "@/components/ui/toast";
import type { Relationship, Table } from "@/connections/knowledge";
import { cn } from "@/lib/utils";
import { arrange, boundsOf, BOX, edgeOf, neighbours, type Point, type View } from "@/schema/graph";

const MARGIN = 40;
const STEP = 1.3;
const NEAREST = 300;
const FARTHEST = 12_000;
/** A press that moves less than this is a click. */
const STILL = 4;

type Drag = { ref: string | null; x: number; y: number; from: Point; moved: boolean };

/** The tables as boxes and their links as lines. Drag the background to move around, a box to
 * move it; arrow keys, + and - do the same without a mouse. */
export function Diagram({
  tables,
  links,
  current,
  name,
  small = false,
  onOpen,
}: {
  tables: Table[];
  links: Relationship[];
  current: string | null;
  /** The database, for the picture. */
  name: string;
  /** Inside a page of text: lower, and on a touch screen the page still scrolls over it. */
  small?: boolean;
  onOpen: (ref: string) => void;
}) {
  const start = useMemo(() => arrange(tables.map(({ ref }) => ref), links), [tables, links]);
  const [moved, setMoved] = useState<ReadonlyMap<string, Point>>(new Map());
  const [view, setView] = useState<View>(() => whole(start));
  const [hovered, setHovered] = useState<string | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<Drag | null>(null);
  const notify = useToast();
  const at = (ref: string): Point => moved.get(ref) ?? start.get(ref) ?? { x: 0, y: 0 };
  const lit = hovered ?? current;
  const near = lit !== null && start.has(lit) ? neighbours(lit, links) : null;

  const zoom = (factor: number, centre?: Point) => {
    setView((old) => zoomed(old, factor, centre));
  };
  useEffect(() => {
    // React adds wheel listeners as passive, and then the page would scroll along.
    const drawing = svg.current;
    const turn = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) {
        return; // plain scrolling still scrolls the page
      }
      event.preventDefault();
      const point = drawing ? toDrawing(drawing, event) : undefined;
      setView((old) => zoomed(old, Math.exp(event.deltaY / 300), point));
    };
    drawing?.addEventListener("wheel", turn, { passive: false });
    return () => {
      drawing?.removeEventListener("wheel", turn);
    };
  }, []);

  const press = (event: PointerEvent<SVGSVGElement>) => {
    if (event.button !== 0) {
      return;
    }
    const box = (event.target as Element).closest<SVGGElement>("[data-table]");
    const ref = box?.dataset.table ?? null;
    const from = ref === null ? { x: view.x, y: view.y } : at(ref);
    drag.current = { ref, x: event.clientX, y: event.clientY, from, moved: false };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const move = (event: PointerEvent<SVGSVGElement>) => {
    const held = drag.current;
    if (!held) {
      return;
    }
    const [dx, dy] = [event.clientX - held.x, event.clientY - held.y];
    if (!held.moved && Math.hypot(dx, dy) < STILL) {
      return;
    }
    held.moved = true;
    const scale = perPixel(event.currentTarget);
    const { ref, from } = held;
    if (ref === null) {
      setView((old) => ({ ...old, x: from.x - dx * scale, y: from.y - dy * scale }));
    } else {
      setMoved((old) => new Map(old).set(ref, { x: from.x + dx * scale, y: from.y + dy * scale }));
    }
  };
  const release = () => {
    const held = drag.current;
    drag.current = null;
    if (held && !held.moved && held.ref !== null) {
      onOpen(held.ref);
    }
  };
  const keys = (event: KeyboardEvent) => {
    const step = view.width / 8;
    const moves: Record<string, () => void> = {
      ArrowLeft: () => { setView({ ...view, x: view.x - step }); },
      ArrowRight: () => { setView({ ...view, x: view.x + step }); },
      ArrowUp: () => { setView({ ...view, y: view.y - step }); },
      ArrowDown: () => { setView({ ...view, y: view.y + step }); },
      "+": () => { zoom(1 / STEP); },
      "=": () => { zoom(1 / STEP); },
      "-": () => { zoom(STEP); },
      "0": () => { setView(whole(start, moved)); },
    };
    const action = moves[event.key];
    if (action && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      action();
    }
  };
  const save = async () => {
    if (!svg.current) {
      return;
    }
    try {
      saveAs(await picture(svg.current, whole(start, moved), name), `${name} tables.png`);
    } catch {
      notify("The browser couldn't make the picture", { failed: true });
    }
  };

  return (
    <div className="relative overflow-hidden rounded-xl border border-border bg-card">
      <svg
        ref={svg}
        viewBox={`${view.x} ${view.y} ${view.width} ${view.height}`}
        role="group"
        aria-label="Diagram of the tables. The arrow keys move it, plus and minus zoom."
        className={cn(
          "block w-full cursor-grab outline-none select-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset active:cursor-grabbing",
          small ? "h-72 touch-pan-y" : "h-[34rem] touch-none",
        )}
        tabIndex={0}
        onKeyDown={keys}
        onPointerDown={press}
        onPointerMove={move}
        onPointerUp={release}
        onPointerCancel={() => {
          drag.current = null;
        }}
      >
        <g aria-hidden>
          {links.map((link) => (
            <Line
              key={link.id}
              link={link}
              from={at(link.source)}
              to={at(link.target)}
              tone={lit === null || !near ? "plain" : link.source === lit || link.target === lit ? "lit" : "dim"}
            />
          ))}
        </g>
        {tables.map((table) => (
          <TableBox
            key={table.ref}
            table={table}
            at={at(table.ref)}
            current={table.ref === current}
            dim={near !== null && !near.has(table.ref)}
            onHover={setHovered}
            onOpen={onOpen}
          />
        ))}
      </svg>
      <div className="absolute right-3 bottom-3 flex rounded-lg border border-border bg-popover p-1 shadow-lg">
        <IconButton label="Zoom in" onClick={() => { zoom(1 / STEP); }}>
          <Plus />
        </IconButton>
        <IconButton label="Zoom out" onClick={() => { zoom(STEP); }}>
          <Minus />
        </IconButton>
        <IconButton label="Show all" onClick={() => { setView(whole(start, moved)); }}>
          <Maximize2 />
        </IconButton>
        <IconButton label="Save as image" onClick={() => void save()}>
          <Download />
        </IconButton>
      </div>
      <p className="pointer-events-none absolute top-3 left-3 flex flex-wrap gap-x-4 gap-y-1 rounded-md bg-card/85 px-2 py-1 text-xs text-muted-foreground">
        <Key>declared in the database</Key>
        <Key dashed>inferred by dbsay</Key>
      </p>
    </div>
  );
}

function Key({ dashed = false, children }: { dashed?: boolean; children: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <svg aria-hidden width="24" height="4">
        <line x1="0" y1="2" x2="24" y2="2" stroke="currentColor" strokeWidth="2" strokeDasharray={dashed ? "5 4" : undefined} />
      </svg>
      {children}
    </span>
  );
}

function Line({ link, from, to, tone }: { link: Relationship; from: Point; to: Point; tone: "plain" | "lit" | "dim" }) {
  const dashed = link.kind === "inferred" ? "6 5" : undefined;
  const look = {
    fill: "none",
    strokeWidth: tone === "lit" ? 2.5 : 1.5,
    strokeDasharray: dashed,
    className: cn(
      "transition-opacity duration-150",
      tone === "lit" ? "stroke-primary" : "stroke-border-strong",
      tone === "dim" && "opacity-25",
    ),
  };
  if (link.source === link.target) {
    const [x, y] = [from.x + BOX.width / 2, from.y];
    return <path {...look} d={`M${x} ${y - 10}c34 -14 34 34 0 20`} />;
  }
  const [start, end] = [edgeOf(from, to), edgeOf(to, from)];
  return (
    <g>
      <line {...look} x1={start.x} y1={start.y} x2={end.x} y2={end.y} />
      {/* The dot is on the table that is pointed to. */}
      <circle
        cx={end.x}
        cy={end.y}
        r="4"
        className={cn(tone === "lit" ? "fill-primary" : "fill-border-strong", tone === "dim" && "opacity-25")}
      />
    </g>
  );
}

function TableBox({
  table,
  at,
  current,
  dim,
  onHover,
  onOpen,
}: {
  table: Table;
  at: Point;
  current: boolean;
  dim: boolean;
  onHover: (ref: string | null) => void;
  onOpen: (ref: string) => void;
}) {
  const name = table.ref.split(".").at(-1) ?? table.ref;
  const rows = table.row_estimate === null ? table.kind : `${table.row_estimate.toLocaleString()} rows`;
  return (
    <g
      data-table={table.ref}
      transform={`translate(${at.x - BOX.width / 2} ${at.y - BOX.height / 2})`}
      role="button"
      tabIndex={0}
      aria-pressed={current}
      aria-label={`${table.ref}, ${table.kind}, ${rows}`}
      className={cn("group/box cursor-pointer outline-none transition-opacity duration-150", dim && "opacity-50")}
      onPointerEnter={() => {
        onHover(table.ref);
      }}
      onPointerLeave={() => {
        onHover(null);
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onOpen(table.ref);
        }
      }}
    >
      <rect
        width={BOX.width}
        height={BOX.height}
        rx="10"
        strokeWidth={current ? 2.5 : 1.5}
        className={cn(
          "fill-popover transition-colors duration-150 group-hover/box:stroke-primary group-focus-visible/box:stroke-ring",
          current ? "stroke-primary" : "stroke-border-strong",
        )}
      />
      <text x="12" y="21" fontSize="13" fontWeight="600" className="fill-foreground">
        {shorten(name, BOX.width - 24)}
      </text>
      <text x="12" y="37" fontSize="11" className="fill-muted-foreground">
        {rows}
      </text>
    </g>
  );
}

function whole(start: ReadonlyMap<string, Point>, moved: ReadonlyMap<string, Point> = new Map()): View {
  const { x, y, width, height } = boundsOf([...new Map([...start, ...moved]).values()]);
  return {
    x: x - MARGIN,
    y: y - MARGIN,
    width: Math.max(NEAREST, width + 2 * MARGIN),
    height: height + 2 * MARGIN,
  };
}

/** `factor` above 1 shows more. `centre` stays where it is on the screen. */
function zoomed(view: View, factor: number, centre?: Point): View {
  const width = Math.min(FARTHEST, Math.max(NEAREST, view.width * factor));
  const scale = width / view.width;
  const { x, y } = centre ?? { x: view.x + view.width / 2, y: view.y + view.height / 2 };
  return { x: x - (x - view.x) * scale, y: y - (y - view.y) * scale, width, height: view.height * scale };
}

function perPixel(svg: SVGSVGElement): number {
  return 1 / (svg.getScreenCTM()?.a ?? 1);
}

function toDrawing(svg: SVGSVGElement, event: { clientX: number; clientY: number }): Point | undefined {
  const matrix = svg.getScreenCTM();
  return matrix ? new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse()) : undefined;
}

/** The whole diagram, whatever part is on the screen. The picture is copied from the drawing
 * before the first wait, so the view can be put back at once and nobody sees it change. */
function picture(svg: SVGSVGElement, all: View, title: string): Promise<Blob> {
  const before = svg.getAttribute("viewBox") ?? "";
  svg.setAttribute("viewBox", `${all.x} ${all.y} ${all.width} ${all.height}`);
  svg.setAttribute("width", String(all.width));
  svg.setAttribute("height", String(all.height));
  try {
    return chartToPng(svg, title);
  } finally {
    svg.setAttribute("viewBox", before);
    svg.removeAttribute("width");
    svg.removeAttribute("height");
  }
}

function saveAs(file: Blob, name: string): void {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}
