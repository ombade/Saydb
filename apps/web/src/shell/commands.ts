import {
  BookOpen,
  Database,
  LayoutDashboard,
  LogOut,
  type LucideIcon,
  MessageCircle,
  MessagesSquare,
  Moon,
  Plus,
  SquareTerminal,
  Sun,
  Table2,
} from "lucide-react";
import { useMatch, useNavigate } from "react-router";

import { useThreads } from "@/ask/threads";
import { useSignOut } from "@/auth/session";
import { useSchema } from "@/connections/knowledge";
import { useConnections } from "@/connections/queries";
import { useDashboards } from "@/dashboards/queries";
import { useSections } from "@/shell/sections";
import { setTheme, useTheme } from "@/theme/theme";

export interface Command {
  id: string;
  label: string;
  /** Shown small beside the label, and searched too. */
  hint?: string;
  Icon: LucideIcon;
  /** Whether it opens another page. */
  moves: boolean;
  run: () => void;
}

export interface CommandGroup {
  name: string;
  commands: Command[];
  /** How many show before anything is typed. */
  atFirst: number;
}

const MOST = 6;

/** Everything the menu can do from here. Lists that aren't loaded yet are simply missing. */
export function useCommands(): CommandGroup[] {
  const navigate = useNavigate();
  const connectionId = useMatch("/c/:connectionId/*")?.params.connectionId ?? "";
  const connections = useConnections().data ?? [];
  const dashboards = useDashboards().data ?? [];
  const current = connections.find((connection) => connection.id === connectionId);
  const schema = useSchema(connectionId, current != null && current.active_version !== null);
  const threads = useThreads(connectionId, "");
  const sections = useSections();
  const theme = useTheme();
  const signOut = useSignOut();

  const page = (to: string, label: string, Icon: LucideIcon, hint?: string): Command => ({
    id: to,
    label,
    hint,
    Icon,
    moves: true,
    run: () => void navigate(to),
  });
  const base = `/c/${connectionId}`;
  const other = theme === "dark" ? "light" : "dark";
  return [
    {
      name: current?.name ?? "Connection",
      atFirst: MOST,
      commands: current
        ? [
            page(base, "Ask", MessageCircle, "a question"),
            page(`${base}/sql`, current.dialect === "mongodb" ? "Query editor" : "SQL editor", SquareTerminal),
            page(`${base}/schema`, "Schema", Table2, "tables and columns"),
            page(`${base}/schema?view=diagram`, "Diagram", Database, "how tables link"),
            page(`${base}/glossary`, "Glossary", BookOpen, "terms and checked queries"),
          ]
        : [],
    },
    {
      name: "Go to",
      atFirst: sections.length,
      commands: sections.map((section) => page(section.to, section.label, section.icon)),
    },
    {
      name: "Connections",
      atFirst: 3,
      commands: [
        ...connections
          .filter(({ id }) => id !== connectionId)
          .map(({ id, name, dialect }) => page(`/c/${id}`, name, Database, dialect)),
        page("/connections/new", "Connect a database", Plus),
      ],
    },
    {
      name: "Dashboards",
      atFirst: 3,
      commands: dashboards.map(({ id, title, connection_name }) =>
        page(`/dashboards/${id}`, title, LayoutDashboard, connection_name),
      ),
    },
    {
      name: "Tables",
      atFirst: 0,
      commands: (schema.data?.tables ?? []).map(({ ref }) => {
        const dot = ref.lastIndexOf(".");
        return page(
          `${base}/schema?table=${encodeURIComponent(ref)}`,
          ref.slice(dot + 1),
          Table2,
          ref.slice(0, Math.max(dot, 0)),
        );
      }),
    },
    {
      name: "Recent conversations",
      atFirst: 0,
      commands: (threads.data?.pages[0]?.conversations ?? []).map(({ id, title }) =>
        page(`${base}?thread=${id}`, title, MessagesSquare),
      ),
    },
    {
      name: "Actions",
      atFirst: MOST,
      commands: [
        {
          id: "theme",
          label: `Use the ${other} theme`,
          Icon: other === "dark" ? Moon : Sun,
          moves: false,
          run: () => {
            setTheme(other);
          },
        },
        {
          id: "sign-out",
          label: "Sign out",
          hint: "log out",
          Icon: LogOut,
          moves: true,
          run: () => {
            signOut.mutate(undefined, { onSuccess: () => void navigate("/login") });
          },
        },
      ],
    },
  ];
}

/** The groups that match every typed word, best matches first in each. Without a query, the
 * short list to start from. */
export function matching(groups: CommandGroup[], query: string): CommandGroup[] {
  const text = query.trim().toLowerCase();
  const words = text.split(/\s+/);
  return groups
    .map((group) => ({
      ...group,
      commands:
        text === ""
          ? group.commands.slice(0, group.atFirst)
          : group.commands
              .map((command) => ({ command, rank: rankOf(command, text, words) }))
              .filter(({ rank }) => rank !== null)
              .sort((a, b) => (a.rank ?? 0) - (b.rank ?? 0))
              .slice(0, MOST)
              .map(({ command }) => command),
    }))
    .filter(({ commands }) => commands.length > 0);
}

function rankOf({ label, hint = "" }: Command, text: string, words: string[]): number | null {
  const name = label.toLowerCase();
  const all = `${name} ${hint.toLowerCase()}`;
  if (!words.every((word) => all.includes(word))) {
    return null;
  }
  return name === text ? 0 : name.startsWith(text) ? 1 : name.includes(text) ? 2 : 3;
}
