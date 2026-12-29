import { useCallback, useRef } from "react";

import { prefersStill } from "@/play/motion";

/** Plays a movement once, when the element first appears. A ref callback. */
export function useAppear(frames: Keyframe[], duration = 450) {
  const played = useRef(false);
  const start = useRef(frames);
  return useCallback(
    (element: SVGElement | null) => {
      if (!element || played.current) {
        return;
      }
      played.current = true;
      if (!prefersStill() && "animate" in element) {
        element.animate(start.current, { duration, easing: "cubic-bezier(0.2, 0.7, 0.3, 1)" });
      }
    },
    [duration],
  );
}
