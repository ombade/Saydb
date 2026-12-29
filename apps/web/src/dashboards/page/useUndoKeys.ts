import { useEffect } from "react";

const TYPING = "input, textarea, select, [contenteditable], [role=dialog]";

/** Ctrl or Cmd+Z, and with Shift (or Ctrl+Y) the other way. In a field they undo typing. */
export function useUndoKeys(enabled: boolean, undo: () => void, redo: () => void): void {
  useEffect(() => {
    if (!enabled) {
      return;
    }
    const onKey = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      const typing = event.target instanceof Element && event.target.closest(TYPING) !== null;
      if (typing || event.altKey || !(event.ctrlKey || event.metaKey) || (key !== "z" && key !== "y")) {
        return;
      }
      event.preventDefault();
      if (key === "y" || event.shiftKey) {
        redo();
      } else {
        undo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [enabled, undo, redo]);
}
