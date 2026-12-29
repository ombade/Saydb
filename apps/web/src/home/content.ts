import {
  BookOpenCheck,
  Database,
  EyeOff,
  FileClock,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  type LucideIcon,
  MessageCircleQuestion,
  MessagesSquare,
  Rows3,
  ScanSearch,
  ShieldCheck,
  SquareTerminal,
  UsersRound,
} from "lucide-react";

interface Point {
  Icon: LucideIcon;
  title: string;
  text: string;
}

export const STEPS: Point[] = [
  { Icon: Database, title: "Connect", text: "Give it a login that can only read. dbsay checks that before it starts." },
  { Icon: ScanSearch, title: "Read the schema", text: "It learns your tables, columns and links, and says what each table is for." },
  { Icon: MessageCircleQuestion, title: "Ask", text: "Type a question the way you would say it to a colleague." },
  { Icon: ListChecks, title: "Check", text: "See the query, the rows and what was assumed, side by side." },
];

export const FEATURES: (Point & { hue: number })[] = [
  { hue: 230, Icon: MessagesSquare, title: "Keeps the thread", text: "“And by month?” works. Earlier threads are there when you come back." },
  { hue: 295, Icon: MessageCircleQuestion, title: "Asks when unsure", text: "If a question can mean two things, you get to pick instead of a guess." },
  { hue: 155, Icon: BookOpenCheck, title: "Learns your words", text: "Say once what “revenue” means. Save good answers as verified queries." },
  { hue: 85, Icon: SquareTerminal, title: "SQL editor", text: "Write your own queries with completion, history and saved queries." },
  { hue: 25, Icon: UsersRound, title: "Made for teams", text: "Invite people with a link and choose which tables each analyst may read." },
  { hue: 350, Icon: FileClock, title: "Nothing hidden", text: "Every answer has a trace, and admins have an audit log." },
];

export const SAFETY: Point[] = [
  { Icon: KeyRound, title: "A read-only login", text: "Questions use a login of their own. You get a warning if it can do more than read." },
  { Icon: ShieldCheck, title: "Every query is checked", text: "A guard allows only known statements, tables and columns, and caps the rows." },
  { Icon: Rows3, title: "Rows stay out of the model", text: "It sees table and column names, descriptions and sample values, never your results." },
  { Icon: EyeOff, title: "Personal data isn't sampled", text: "Columns found to hold it never have their values read for samples, logged or sent." },
  { Icon: ListChecks, title: "Changes wait for a yes", text: "You see the affected rows first, and nothing runs until someone approves it." },
  { Icon: LayoutDashboard, title: "Sharing keeps the limits", text: "A shared dashboard shows each person only the tables they may read." },
];

export const DATABASES = [
  { name: "PostgreSQL", text: "Questions, dashboards and approved changes" },
  { name: "MySQL", text: "Questions and dashboards" },
  { name: "MongoDB", text: "Questions and approved changes" },
];
