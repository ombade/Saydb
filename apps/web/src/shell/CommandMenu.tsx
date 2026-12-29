import * as Dialog from "@radix-ui/react-dialog";
import { CornerDownLeft, MessageCircle, Search } from "lucide-react";
import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { useLocation, useMatch, useNavigate } from "react-router";

import { useConnections } from "@/connections/queries";
import { cn } from "@/lib/utils";
import { Mascot } from "@/play/Mascot";
import { type Command, matching, useCommands } from "@/shell/commands";

const ON_MAC = /mac|iphone|ipad/i.test(navigator.userAgent);

/** The button in the top bar and the menu it opens, also with Ctrl+K or Cmd+K. */
export function CommandMenu() {
  const [open, setOpen] = useState(false);
  const opener = useRef<Element | null>(null);
  const moved = useRef(false);

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      // On a Mac, Ctrl+K deletes to the end of the line.
      const held = ON_MAC ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
      if (!held || event.altKey || event.shiftKey || event.key.toLowerCase() !== "k") {
        return;
      }
      event.preventDefault(); // some browsers go to their own search
      setOpen((shown) => {
        // Not over another dialog: that one may hold something half typed.
        return !shown && document.querySelector("[role=dialog], [role=alertdialog]") === null;
      });
    };
    // Before the page's own handlers, so that the SQL editor doesn't take the key.
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
    };
  }, []);

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger asChild>
        <button
          type="button"
          aria-label="Search and commands"
          aria-keyshortcuts={ON_MAC ? "Meta+K" : "Control+K"}
          className="flex h-8 items-center gap-2 rounded-md border border-border bg-card px-2 text-sm text-muted-foreground transition-colors duration-150 outline-none hover:border-border-strong hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Search aria-hidden className="size-4" />
          <span className="hidden sm:inline">Search</span>
          <kbd className="hidden rounded border border-border px-1 font-mono text-xs sm:inline">
            {ON_MAC ? "⌘K" : "Ctrl K"}
          </kbd>
        </button>
      </Dialog.Trigger>
      {/* A dashboard in full screen shows only what is inside it. */}
      <Dialog.Portal container={document.fullscreenElement}>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content
          aria-describedby={undefined}
          onOpenAutoFocus={() => {
            opener.current = document.activeElement;
            moved.current = false;
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const target = moved.current ? document.getElementById("content") : opener.current;
            if (target instanceof HTMLElement) {
              target.focus({ preventScroll: true });
            }
          }}
          className="fixed inset-x-4 top-[12vh] z-50 mx-auto flex max-h-[70vh] max-w-xl animate-enter flex-col overflow-hidden rounded-2xl border border-border bg-popover text-sm shadow-xl outline-none"
        >
          <Dialog.Title className="sr-only">Search and commands</Dialog.Title>
          <Finder
            onRun={(command) => {
              moved.current = command.moves;
              setOpen(false);
              command.run();
            }}
          />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** A box to type in and what matches. The box keeps the focus; the arrows move the choice. */
function Finder({ onRun }: { onRun: (command: Command) => void }) {
  const id = useId();
  const [query, setQuery] = useState("");
  const [chosen, setChosen] = useState(0);
  const all = useCommands();
  const ask = useAskCommand(query.trim());
  const found = matching(all, query);
  const groups = ask ? [...found, { name: "Ask", commands: [ask], atFirst: 1 }] : found;
  const commands = groups.flatMap((group) => group.commands);
  // Lists that load later can make this one shorter or longer.
  const active = Math.min(chosen, commands.length - 1);
  const optionId = (command: Command) => `${id}-${commands.indexOf(command)}`;

  const onKeyDown = (event: KeyboardEvent) => {
    const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
    if (step !== 0 && commands.length > 0) {
      event.preventDefault();
      const next = (active + step + commands.length) % commands.length;
      setChosen(next);
      document.getElementById(`${id}-${next}`)?.scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter" && !event.nativeEvent.isComposing) {
      event.preventDefault();
      const command = commands[active];
      if (command) {
        onRun(command);
      }
    }
  };

  return (
    <>
      <div className="flex items-center gap-3 border-b border-border px-4">
        <Search aria-hidden className="size-4 shrink-0 text-muted-foreground" />
        <input
          role="combobox"
          aria-label="Search pages, tables, dashboards and conversations"
          aria-expanded
          aria-controls={`${id}-list`}
          aria-activedescendant={active >= 0 ? `${id}-${active}` : undefined}
          aria-autocomplete="list"
          autoComplete="off"
          spellCheck={false}
          maxLength={500}
          placeholder="Where to?"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setChosen(0);
          }}
          onKeyDown={onKeyDown}
          className="h-12 min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
        />
      </div>
      {commands.length === 0 ? (
        <div role="status" className="flex flex-col items-center gap-2 p-8 text-muted-foreground">
          <Mascot mood="puzzled" className="size-14" />
          Nothing here has that name.
        </div>
      ) : null}
      <div id={`${id}-list`} role="listbox" aria-label="Results" className="min-h-0 overflow-y-auto p-2">
        {groups.map((group) => (
          <div key={group.name} role="group" aria-label={group.name}>
            <p aria-hidden className="px-2 pt-2 pb-1 text-xs font-medium text-muted-foreground">
              {group.name}
            </p>
            {group.commands.map((command) => {
              const selected = commands[active] === command;
              return (
                <div
                  key={command.id}
                  id={optionId(command)}
                  role="option"
                  aria-selected={selected}
                  onPointerMove={() => {
                    setChosen(commands.indexOf(command));
                  }}
                  onClick={() => {
                    onRun(command);
                  }}
                  className={cn(
                    "flex cursor-pointer items-center gap-3 rounded-md px-2 py-2",
                    selected && "bg-muted",
                  )}
                >
                  <command.Icon
                    aria-hidden
                    className={cn("size-4 shrink-0 text-muted-foreground", selected && "text-primary")}
                  />
                  <span className="truncate">{command.label}</span>
                  {command.hint ? (
                    <span className="shrink-0 text-xs text-muted-foreground">{command.hint}</span>
                  ) : null}
                  {selected ? <CornerDownLeft aria-hidden className="ml-auto size-3.5 shrink-0 text-muted-foreground" /> : null}
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </>
  );
}

/** What was typed, as a question: to the connection that is open, or the first one that has
 * been read. In an open conversation it is a follow-up. */
function useAskCommand(question: string): Command | null {
  const navigate = useNavigate();
  const location = useLocation();
  const openId = useMatch("/c/:connectionId/*")?.params.connectionId;
  const ready = (useConnections().data ?? []).filter(({ active_version }) => active_version !== null);
  const target = openId === undefined ? ready[0] : ready.find(({ id }) => id === openId);
  if (question === "" || !target) {
    return null;
  }
  const pathname = `/c/${target.id}`;
  return {
    id: "ask",
    label: `Ask ${target.name}: “${question}”`,
    Icon: MessageCircle,
    moves: true,
    run: () => {
      const search = location.pathname === pathname ? location.search : "";
      void navigate({ pathname, search }, { state: { question } });
    },
  };
}
