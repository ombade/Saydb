import { useCallback, useSyncExternalStore } from "react";

function subscribe(changed: () => void) {
  document.addEventListener("fullscreenchange", changed);
  return () => {
    document.removeEventListener("fullscreenchange", changed);
  };
}

/** Full screen for one element. `toggle` is null where the browser has no such thing, such as
 * on an iPhone. Escape leaves it; the browser does that. */
export function useFullScreen(element: HTMLElement | null) {
  const active = useSyncExternalStore(
    subscribe,
    () => element !== null && document.fullscreenElement === element,
  );
  const toggle = useCallback(() => {
    if (document.fullscreenElement) {
      void document.exitFullscreen();
    } else {
      // Refused only when the page has no permission, and then nothing changes.
      element?.requestFullscreen().catch(() => undefined);
    }
  }, [element]);
  // jsdom has no `fullscreenEnabled` at all, whatever the types say.
  return { active, toggle: "fullscreenEnabled" in document && document.fullscreenEnabled ? toggle : null };
}
