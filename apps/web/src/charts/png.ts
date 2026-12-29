import { textWidth } from "@/charts/text";
import type { ChartKind } from "@/dashboards/types";

const INLINED = [
  "fill",
  "fill-opacity",
  "stroke",
  "stroke-width",
  "stroke-linejoin",
  "stroke-linecap",
  "opacity",
  "stop-color",
  "font-family",
  "font-size",
  "font-weight",
  "font-variant-numeric",
  "text-anchor",
];
const PADDING = 20;
const HEADER = 32;
const TITLE = 16;
/** Browsers refuse canvases much larger than this. */
const LONGEST_SIDE = 8_000;

/** Numbers and tables aren't drawings. An empty chart isn't one either: look for the svg. */
export function canExportPng(kind: ChartKind): boolean {
  return kind !== "number" && kind !== "table";
}

/** The drawing as a file of its own. Inside an image there is no page, so classes and variables
 * are replaced by the colours and fonts they stand for now. */
export function standalone(svg: SVGSVGElement): string {
  const copy = svg.cloneNode(true) as SVGSVGElement;
  const originals = [svg, ...svg.querySelectorAll("*")];
  [copy, ...copy.querySelectorAll("*")].forEach((element, index) => {
    const original = originals[index];
    if (!original) {
      return;
    }
    const style = getComputedStyle(original);
    const css = INLINED.map((name) => [name, style.getPropertyValue(name)] as const)
      .filter(([, value]) => value !== "")
      .map(([name, value]) => `${name}:${value}`)
      .join(";");
    element.setAttribute("style", css);
    element.removeAttribute("class");
  });
  copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  return new XMLSerializer().serializeToString(copy);
}

/** A picture of a chart with its title, twice as large as on the page, on the card's colour. */
export async function chartToPng(svg: SVGSVGElement, title: string): Promise<Blob> {
  const { width, height } = svg.viewBox.baseVal;
  const image = new Image();
  // The content security policy allows data: images and not blob: ones.
  image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(standalone(svg))}`;
  await image.decode();

  const [fullWidth, fullHeight] = [width + 2 * PADDING, height + HEADER + 2 * PADDING];
  const scale = Math.min(2, LONGEST_SIDE / Math.max(fullWidth, fullHeight));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(fullWidth * scale);
  canvas.height = Math.round(fullHeight * scale);
  const context = canvas.getContext("2d");
  if (!context) {
    throw new Error("This browser can't draw the picture");
  }
  const style = getComputedStyle(svg);
  context.scale(scale, scale);
  context.fillStyle = style.getPropertyValue("--card").trim() || "white";
  context.fillRect(0, 0, fullWidth, fullHeight);
  context.fillStyle = style.getPropertyValue("--foreground").trim() || "black";
  const size = Math.max(11, Math.min(TITLE, (TITLE * width) / textWidth(title, TITLE)));
  context.font = `600 ${size}px ${style.fontFamily}`;
  context.textBaseline = "top";
  context.fillText(title, PADDING, PADDING, width);
  context.drawImage(image, PADDING, PADDING + HEADER, width, height);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) {
        resolve(blob);
      } else {
        reject(new Error("The picture couldn't be made"));
      }
    }, "image/png");
  });
}
