import type { Contents, Dashboard, StoredChart } from "@/dashboards/types";

const KEPT_STEPS = 50;

export type By = "hand" | "words";

/** The contents being edited, the steps around them, and what the server has. */
export interface Draft {
  past: Contents[];
  present: Contents;
  future: Contents[];
  /** Who made the last change; null right after an undo, a redo or a load. */
  lastBy: By | null;
  saved: Contents;
  version: number;
  saving: boolean;
  /** Why the last save failed, and for which contents. */
  failure: { error: Error; contents: Contents } | null;
  /** Someone else saved in between. Nothing is saved until the person decides. */
  conflict: boolean;
}

export type DraftAction =
  | { type: "change"; update: (contents: Contents) => Contents; by?: By }
  | { type: "undo" }
  | { type: "redo" }
  | { type: "saving" }
  | { type: "saved"; contents: Contents; version: number }
  | { type: "failed"; error: Error; contents: Contents; conflict: boolean }
  /** `onlyIfUntouched`: a newer copy came in by itself, so it may not replace someone's work. */
  | { type: "load"; dashboard: Dashboard; onlyIfUntouched?: boolean };

export function contentsOf({ title, range, charts }: Dashboard): Contents {
  return { title, range, charts };
}

export function draftOf(dashboard: Dashboard): Draft {
  const contents = contentsOf(dashboard);
  return {
    past: [],
    present: contents,
    future: [],
    lastBy: null,
    saved: contents,
    version: dashboard.version,
    saving: false,
    failure: null,
    conflict: false,
  };
}

export const isDirty = (draft: Draft) => draft.present !== draft.saved;

/** Whether an autosave should be on its way. A failed save waits for a change or "Try again". */
export function saveIsDue(draft: Draft): boolean {
  return (
    isDirty(draft) && !draft.saving && !draft.conflict && draft.failure?.contents !== draft.present
  );
}

/** The API runs the SQL it has stored, so a new or changed chart has no data until it is saved. */
export function isStored(draft: Draft, chart: StoredChart): boolean {
  return draft.saved.charts.some(
    (stored) =>
      stored.id === chart.id &&
      stored.sql === chart.sql &&
      (stored.date_column ?? null) === (chart.date_column ?? null),
  );
}

export function draftReducer(draft: Draft, action: DraftAction): Draft {
  switch (action.type) {
    case "change": {
      const present = action.update(draft.present);
      if (present === draft.present) {
        return draft;
      }
      const past = [...draft.past, draft.present].slice(-KEPT_STEPS);
      return { ...draft, past, present, future: [], lastBy: action.by ?? "hand" };
    }
    case "undo": {
      const before = draft.past.at(-1);
      return before
        ? {
            ...draft,
            past: draft.past.slice(0, -1),
            present: before,
            future: [draft.present, ...draft.future],
            lastBy: null,
          }
        : draft;
    }
    case "redo": {
      const [next, ...future] = draft.future;
      return next
        ? { ...draft, past: [...draft.past, draft.present], present: next, future, lastBy: null }
        : draft;
    }
    case "saving":
      return { ...draft, saving: true, failure: null };
    case "saved":
      return { ...draft, saving: false, saved: action.contents, version: action.version };
    case "failed":
      return {
        ...draft,
        saving: false,
        conflict: action.conflict,
        failure: { error: action.error, contents: action.contents },
      };
    case "load": {
      const untouched = !isDirty(draft) && !draft.saving && !draft.conflict;
      if (action.onlyIfUntouched && (!untouched || action.dashboard.version <= draft.version)) {
        return draft;
      }
      return draftOf(action.dashboard);
    }
  }
}
