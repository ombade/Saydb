import { useCallback, useEffect, useReducer, useRef, useState } from "react";

import {
  type By,
  draftOf,
  draftReducer,
  isDirty,
  saveIsDue,
} from "@/dashboards/page/draft";
import { Saver } from "@/dashboards/page/saver";
import { useSaveDashboard } from "@/dashboards/queries";
import type { Contents, Dashboard } from "@/dashboards/types";

const SAVE_AFTER_MS = 800;

/** The contents of an open dashboard with undo, saved by itself shortly after each change.
 * Someone who may not edit can still change the range; that stays in their browser. */
export function useDraft(dashboard: Dashboard) {
  const canEdit = dashboard.can_edit;
  const [draft, dispatch] = useReducer(draftReducer, dashboard, draftOf);
  const { mutateAsync } = useSaveDashboard(dashboard.id);
  const [saver] = useState(
    () => new Saver({ contents: draft.saved, version: draft.version }, mutateAsync, dispatch),
  );
  const latest = useRef(draft);
  useEffect(() => {
    latest.current = draft;
  }, [draft]);

  // The cache can hold an older copy that is shown first, and the current one comes after it.
  useEffect(() => {
    dispatch({ type: "load", dashboard, onlyIfUntouched: true });
  }, [dashboard]);
  // A load replaces `saved` together with the version; a save has told the saver already.
  useEffect(() => {
    if (!draft.saving && !draft.conflict) {
      saver.reset({ contents: draft.saved, version: draft.version });
    }
  }, [saver, draft.saved, draft.version, draft.saving, draft.conflict]);

  const flush = useCallback(
    () => (canEdit ? saver.save(latest.current.present) : Promise.resolve(true)),
    [canEdit, saver],
  );

  const due = canEdit && saveIsDue(draft);
  useEffect(() => {
    if (!due) {
      return;
    }
    const timer = window.setTimeout(() => void flush(), SAVE_AFTER_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [due, draft.present, flush]);

  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === "hidden") {
        void flush();
      }
    };
    // Closing the tab can cut a save off, so the browser asks first.
    const onLeave = (event: BeforeUnloadEvent) => {
      if (canEdit && isDirty(latest.current)) {
        event.preventDefault();
      }
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("beforeunload", onLeave);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("beforeunload", onLeave);
      void flush();
    };
  }, [canEdit, flush]);

  return {
    draft,
    flush,
    change: useCallback((update: (contents: Contents) => Contents, by?: By) => {
      dispatch({ type: "change", update, by });
    }, []),
    undo: useCallback(() => {
      dispatch({ type: "undo" });
    }, []),
    redo: useCallback(() => {
      dispatch({ type: "redo" });
    }, []),
    /** The contents right now, for an answer that arrives later. */
    current: useCallback(() => latest.current.present, []),
    load: useCallback((theirs: Dashboard) => {
      dispatch({ type: "load", dashboard: theirs });
    }, []),
    stopSaving: useCallback(() => {
      saver.stop();
    }, [saver]),
  };
}
