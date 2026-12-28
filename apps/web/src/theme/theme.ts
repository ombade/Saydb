import { useSyncExternalStore } from "react";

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

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, current);
}
