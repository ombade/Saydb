import { autocompletion, closeBrackets, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { sql, type SQLNamespace } from "@codemirror/lang-sql";
import { bracketMatching, syntaxHighlighting } from "@codemirror/language";
import { Compartment, EditorState, Prec } from "@codemirror/state";
import {
  drawSelection,
  EditorView,
  highlightActiveLine,
  keymap,
  lineNumbers,
  placeholder,
} from "@codemirror/view";
import { type Ref, useEffect, useImperativeHandle, useRef } from "react";

import { dialectOf, sqlClasses } from "@/sql/highlight";

export interface SqlEditorHandle {
  /** The selected text when there is a selection, otherwise everything. */
  runnable: () => string;
  text: () => string;
  replace: (text: string) => void;
  /** Put `text` where the cursor is. */
  insert: (text: string) => void;
}

const LOOK = EditorView.theme({
  "&": { fontSize: "13px", height: "100%", backgroundColor: "transparent" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "var(--font-mono)", lineHeight: "1.65" },
  ".cm-content": { caretColor: "var(--foreground)", padding: "12px 0" },
  ".cm-cursor": { borderLeftColor: "var(--foreground)" },
  ".cm-gutters": {
    backgroundColor: "transparent",
    color: "var(--muted-foreground)",
    border: "none",
    paddingLeft: "6px",
  },
  ".cm-activeLine": { backgroundColor: "color-mix(in oklab, var(--muted) 45%, transparent)" },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground": {
    backgroundColor: "color-mix(in oklab, var(--primary) 30%, transparent) !important",
  },
  ".cm-placeholder": { color: "var(--muted-foreground)" },
  ".cm-tooltip": {
    backgroundColor: "var(--popover)",
    border: "1px solid var(--border)",
    borderRadius: "8px",
    overflow: "hidden",
  },
  ".cm-tooltip-autocomplete > ul > li[aria-selected]": {
    backgroundColor: "var(--primary)",
    color: "var(--primary-foreground)",
  },
});

/** CodeMirror, wrapped. It keeps its own text; React reads it through `ref`. Tab indents, and
 * Escape then Tab leaves the editor, so keyboard users aren't trapped. */
export function SqlEditor({
  ref,
  initial,
  dialect,
  tables,
  onRun,
  onChange,
}: {
  ref: Ref<SqlEditorHandle>;
  initial: string;
  dialect: string;
  /** Tables and their columns, for completion. */
  tables: SQLNamespace;
  onRun: () => void;
  onChange: (text: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const language = useRef(new Compartment());
  // The editor is made once; it calls whatever the latest render passed.
  const latest = useRef({ onRun, onChange });
  useEffect(() => {
    latest.current = { onRun, onChange };
  });

  useEffect(() => {
    if (host.current === null) {
      return;
    }
    const editor = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: initial,
        extensions: [
          lineNumbers(),
          history(),
          drawSelection(),
          bracketMatching(),
          closeBrackets(),
          autocompletion(),
          highlightActiveLine(),
          syntaxHighlighting(sqlClasses),
          language.current.of([]),
          placeholder(dialect === "mongodb" ? '{"collection": "…", "pipeline": […]}' : "select …"),
          LOOK,
          EditorView.contentAttributes.of({ "aria-label": "SQL" }),
          Prec.highest(
            keymap.of([
              {
                key: "Mod-Enter",
                run: () => {
                  latest.current.onRun();
                  return true;
                },
              },
            ]),
          ),
          keymap.of([...completionKeymap, ...defaultKeymap, ...historyKeymap, indentWithTab]),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) {
              latest.current.onChange(update.state.doc.toString());
            }
          }),
        ],
      }),
    });
    view.current = editor;
    return () => {
      view.current = null;
      editor.destroy();
    };
    // `initial` is only the first text; later changes come through `replace`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    view.current?.dispatch({
      effects: language.current.reconfigure(
        // MongoDB queries are JSON, where SQL's colours and completion would be wrong.
        dialect === "mongodb" ? [] : sql({ dialect: dialectOf(dialect), schema: tables }),
      ),
    });
  }, [dialect, tables]);

  useImperativeHandle(ref, () => ({
    text: () => view.current?.state.doc.toString() ?? "",
    runnable: () => {
      const state = view.current?.state;
      if (!state) {
        return "";
      }
      const { from, to } = state.selection.main;
      return from === to ? state.doc.toString() : state.sliceDoc(from, to);
    },
    replace: (text) => {
      const editor = view.current;
      editor?.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: text } });
      editor?.focus();
    },
    insert: (text) => {
      const editor = view.current;
      editor?.dispatch(editor.state.replaceSelection(text));
      editor?.focus();
    },
  }));

  return <div ref={host} className="h-full overflow-hidden" />;
}
