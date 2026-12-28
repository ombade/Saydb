import { useSyncExternalStore } from "react";

import { prefersStill } from "@/play/motion";

export type Theme = "dark" | "light";

// public/theme.js reads the same key before React starts.
const KEY = "dbsay-theme";
const CHANGED = "dbsay-theme-changed";

function current(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener(CHANGED, onChange);
  return () => {
    window.removeEventListener(CHANGED, onChange);
  };
}

export function setTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    // Storage is blocked in some private windows; the choice then lasts until a reload.
  }
  window.dispatchEvent(new Event(CHANGED));
}

/** Change the theme with the new one spreading out from `source`, where the browser can. */
export function revealTheme(theme: Theme, source: Element): void {
  if (prefersStill() || !("startViewTransition" in document)) {
    setTheme(theme);
    return;
  }
  const box = source.getBoundingClientRect();
  const root = document.documentElement;
  root.style.setProperty("--reveal-x", `${box.left + box.width / 2}px`);
  root.style.setProperty("--reveal-y", `${box.top + box.height / 2}px`);
  document.startViewTransition(() => {
    setTheme(theme);
  });
}

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, current);
}
