const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31_536_000],
  ["month", 2_592_000],
  ["week", 604_800],
  ["day", 86_400],
  ["hour", 3_600],
  ["minute", 60],
];

/** How long ago something changed: "2 hours ago", "yesterday", "just now". */
export function changedAgo(when: string, now = Date.now()): string {
  const seconds = Math.max(0, (now - new Date(when).getTime()) / 1_000);
  const unit = UNITS.find(([, length]) => seconds >= length);
  return unit
    ? new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(-Math.floor(seconds / unit[1]), unit[0])
    : "just now";
}
