import { useState } from "react";

const KEY = "dbsay-sidebar-pinned";

/** Whether the sidebar stays open, remembered in this browser. */
export function usePinned(): [boolean, () => void] {
  const [pinned, setPinned] = useState(read);
  const toggle = () => {
    setPinned(!pinned);
    try {
      localStorage.setItem(KEY, String(!pinned));
    } catch {
      // Storage is blocked in some private windows; the choice then lasts until a reload.
    }
  };
  return [pinned, toggle];
}

function read(): boolean {
  try {
    return localStorage.getItem(KEY) === "true";
  } catch {
    return false;
  }
}
