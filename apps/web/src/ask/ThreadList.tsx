import * as Menu from "@radix-ui/react-dropdown-menu";
import { Ellipsis, MessageSquare, Pencil, Plus, Trash2 } from "lucide-react";
import { type SyntheticEvent, useState } from "react";
import { Link } from "react-router";

import { type Thread, useDeleteThread, useRenameThread, useThreads } from "@/ask/threads";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

/** Past conversations on this connection. Only the person who asked sees them. */
export function ThreadList({
  connectionId,
  currentId,
  onNew,
}: {
  connectionId: string;
  currentId: string | null;
  onNew: () => void;
}) {
  const [search, setSearch] = useState("");
  const threads = useThreads(connectionId, search.trim());
  const all = threads.data?.pages.flatMap((page) => page.conversations) ?? [];
  return (
    <aside aria-label="Conversations" className="flex flex-col gap-3">
      <Button variant="secondary" onClick={onNew}>
        <Plus aria-hidden />
        New conversation
      </Button>
      <Input
        aria-label="Search conversations"
        placeholder="Search conversations"
        value={search}
        onChange={(event) => {
          setSearch(event.target.value);
        }}
      />
      {threads.isPending ? <Skeleton /> : null}
      {threads.isError ? <ErrorNote error={threads.error} /> : null}
      {threads.isSuccess && all.length === 0 ? (
        <p className="px-2 text-sm text-muted-foreground">
          {search ? "No conversation matches." : "Your conversations will be kept here."}
        </p>
      ) : null}
      <ul className="flex max-h-64 flex-col gap-0.5 overflow-y-auto lg:max-h-[calc(100vh-22rem)]">
        {all.map((thread) => (
          <li key={thread.id}>
            <ThreadRow
              connectionId={connectionId}
              thread={thread}
              current={thread.id === currentId}
              onDeleted={onNew}
            />
          </li>
        ))}
      </ul>
      {threads.hasNextPage ? (
        <Button
          variant="ghost"
          size="sm"
          loading={threads.isFetchingNextPage}
          onClick={() => void threads.fetchNextPage()}
        >
          Older
        </Button>
      ) : null}
    </aside>
  );
}

function ThreadRow({
  connectionId,
  thread,
  current,
  onDeleted,
}: {
  connectionId: string;
  thread: Thread;
  current: boolean;
  onDeleted: () => void;
}) {
  const [mode, setMode] = useState<"show" | "rename" | "delete">("show");
  const remove = useDeleteThread(connectionId);
  if (mode === "rename") {
    return (
      <RenameForm
        connectionId={connectionId}
        thread={thread}
        onDone={() => {
          setMode("show");
        }}
      />
    );
  }
  if (mode === "delete") {
    return (
      <div className="flex animate-enter flex-col gap-2 rounded-md border border-destructive/40 p-2 text-sm">
        <p>Delete “{thread.title}”? It can't be brought back.</p>
        {remove.isError ? <ErrorNote error={remove.error} /> : null}
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="destructive"
            loading={remove.isPending}
            onClick={() => {
              remove.mutate(thread.id, {
                onSuccess: () => {
                  if (current) {
                    onDeleted();
                  }
                },
              });
            }}
          >
            Delete
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setMode("show");
            }}
          >
            Keep
          </Button>
        </div>
      </div>
    );
  }
  return (
    <div
      className={cn(
        "group/thread flex items-center rounded-md transition-colors duration-100",
        current ? "bg-primary/10" : "hover:bg-muted",
      )}
    >
      <Link
        to={{ search: `?thread=${thread.id}` }}
        aria-current={current ? "true" : undefined}
        title={thread.title}
        className={cn(
          "flex min-w-0 flex-1 items-center gap-2 px-2 py-2 text-sm",
          current ? "font-medium text-primary" : "text-foreground",
        )}
      >
        <MessageSquare aria-hidden className="size-3.5 shrink-0 opacity-60" />
        <span className="truncate">{thread.title}</span>
      </Link>
      <Menu.Root>
        <Menu.Trigger asChild>
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Options for ${thread.title}`}
            className="opacity-100 group-hover/thread:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 lg:opacity-0"
          >
            <Ellipsis />
          </Button>
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Content
            align="end"
            className="z-50 min-w-36 animate-enter rounded-md border border-border bg-popover p-1 text-sm shadow-lg"
          >
            <Menu.Item
              onSelect={() => {
                setMode("rename");
              }}
              className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 outline-none data-highlighted:bg-muted"
            >
              <Pencil aria-hidden className="size-3.5" />
              Rename
            </Menu.Item>
            <Menu.Item
              onSelect={() => {
                setMode("delete");
              }}
              className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-destructive outline-none data-highlighted:bg-destructive/10"
            >
              <Trash2 aria-hidden className="size-3.5" />
              Delete
            </Menu.Item>
          </Menu.Content>
        </Menu.Portal>
      </Menu.Root>
    </div>
  );
}

function RenameForm({
  connectionId,
  thread,
  onDone,
}: {
  connectionId: string;
  thread: Thread;
  onDone: () => void;
}) {
  const [title, setTitle] = useState(thread.title);
  const rename = useRenameThread(connectionId);
  return (
    <form
      className="flex flex-col gap-2 p-1"
      onSubmit={(event: SyntheticEvent<HTMLFormElement>) => {
        event.preventDefault();
        rename.mutate({ id: thread.id, title: title.trim() }, { onSuccess: onDone });
      }}
    >
      <Input
        autoFocus
        aria-label="New title"
        value={title}
        maxLength={200}
        onChange={(event) => {
          setTitle(event.target.value);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            onDone();
          }
        }}
      />
      {rename.isError ? <ErrorNote error={rename.error} /> : null}
      <div className="flex gap-2">
        <Button size="sm" type="submit" loading={rename.isPending} disabled={title.trim() === ""}>
          Rename
        </Button>
        <Button size="sm" type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
