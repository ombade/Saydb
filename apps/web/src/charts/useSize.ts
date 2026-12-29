import { useCallback, useState } from "react";

export interface Size {
  width: number;
  height: number;
}

/** What a chart is drawn at where nothing can be measured, as in jsdom, and the height it takes
 * in a parent that has none. */
const FALLBACK: Size = { width: 480, height: 240 };

/** The size of an element, kept up to date. Null until it is measured, so nothing is drawn at
 * one size and then again at another. */
export function useSize(): [(element: HTMLElement | null) => (() => void) | undefined, Size | null] {
  const [size, setSize] = useState<Size | null>(() => ("ResizeObserver" in window ? null : FALLBACK));
  const measure = useCallback((element: HTMLElement | null) => {
    if (!element || !("ResizeObserver" in window)) {
      return undefined;
    }
    const observer = new ResizeObserver(([entry]) => {
      if (!entry || entry.contentRect.width < 1) {
        return;
      }
      const width = Math.floor(entry.contentRect.width);
      const height = Math.floor(entry.contentRect.height) || FALLBACK.height;
      setSize((old) => (old?.width === width && old.height === height ? old : { width, height }));
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, []);
  return [measure, size];
}
