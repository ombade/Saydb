import { Sparkles, Undo2, X } from "lucide-react";
import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { Input } from "@/components/ui/input";
import type { By } from "@/dashboards/page/draft";
import { applyEdits, type LeftOut, newIds } from "@/dashboards/page/contents";
import { useEditInWords } from "@/dashboards/queries";
import type { Contents } from "@/dashboards/types";
import { Mascot } from "@/play/Mascot";

const MAX_REQUEST = 2_000;

interface Reply {
  note: string;
  leftOut: LeftOut[];
  changed: boolean;
}

/** Changes the dashboard from a sentence. The reply is applied at once and can be undone. */
export function WordsBox({
  dashboardId,
  empty,
  canUndo,
  current,
  onChange,
  onUndo,
}: {
  dashboardId: string;
  /** Whether there are no charts yet, which makes this the main thing on the page. */
  empty: boolean;
  /** Whether the last change is still the one made here. */
  canUndo: boolean;
  current: () => Contents;
  onChange: (update: (contents: Contents) => Contents, by: By) => void;
  onUndo: () => void;
}) {
  const [text, setText] = useState("");
  const [reply, setReply] = useState<Reply | null>(null);
  const edit = useEditInWords(dashboardId);
  const ask = async (request: string) => {
    setReply(null);
    try {
      const { edits, note, left_out } = await edit.mutateAsync({ request, charts: current().charts });
      const now = current(); // charts may have been moved while waiting
      const ids = newIds(now, edits.length);
      const applied = applyEdits(now, edits, ids);
      onChange((contents) => applyEdits(contents, edits, ids).contents, "words");
      setReply({
        note,
        leftOut: [...left_out, ...applied.leftOut],
        changed: applied.contents !== now,
      });
      setText("");
    } catch {
      // shown below as edit.error
    }
  };
  return (
    <section aria-label="Change in words" className="flex flex-col gap-2 text-sm print:hidden">
      <form
        className="flex items-center gap-2 rounded-xl border border-border bg-card p-1.5 transition duration-150 focus-within:border-primary focus-within:ring-4 focus-within:ring-primary/15"
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() !== "" && !edit.isPending) {
            void ask(text.trim());
          }
        }}
      >
        <Sparkles aria-hidden className="ml-2 size-4 shrink-0 text-primary" />
        <Input
          aria-label={empty ? "Describe a chart" : "What to change"}
          placeholder={empty ? "Revenue per month as a line…" : "Make this monthly, add top 10 customers…"}
          value={text}
          maxLength={MAX_REQUEST}
          disabled={edit.isPending}
          className="h-8 border-transparent bg-transparent px-1 not-disabled:hover:border-transparent focus-visible:ring-0"
          onChange={(event) => {
            setText(event.target.value);
          }}
        />
        <Button size="sm" type="submit" disabled={text.trim() === "" || edit.isPending}>
          {empty ? "Add it" : "Change"}
        </Button>
      </form>
      {edit.isPending ? (
        <div role="status" className="flex animate-enter items-center gap-3 px-2">
          <Mascot mood="thinking" className="size-12" />
          Working on it. You can keep using the dashboard.
        </div>
      ) : null}
      {edit.error ? <ErrorNote error={edit.error} /> : null}
      {reply ? (
        <div className="flex animate-enter items-start gap-2 rounded-xl border border-border bg-card p-3">
          <div role="status" className="min-w-0 flex-1">
            <p>{reply.note || (reply.changed ? "Done." : "Nothing changed.")}</p>
            {reply.leftOut.length > 0 ? (
              <ul className="mt-1 text-muted-foreground">
                {reply.leftOut.map(({ title, reason }, index) => (
                  <li key={index}>
                    Left out “{title}”: {reason}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
          {reply.changed && canUndo ? (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                onUndo();
                setReply(null);
              }}
            >
              <Undo2 aria-hidden />
              Undo this
            </Button>
          ) : null}
          <IconButton
            label="Close"
            onClick={() => {
              setReply(null);
            }}
          >
            <X />
          </IconButton>
        </div>
      ) : null}
    </section>
  );
}
