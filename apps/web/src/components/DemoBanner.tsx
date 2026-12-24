import { useInfo } from "@/api/info";

/** Shown on every page of the public demo, so nobody mistakes it for a place for real data. */
export function DemoBanner() {
  const info = useInfo();
  if (info.mode !== "demo") {
    return null;
  }
  return (
    <aside
      aria-label="Demo"
      className="border-b border-border bg-muted px-6 py-2 text-center text-sm text-muted-foreground"
    >
      Public demo on a sample database ({info.sample_name ?? "Pagila"}). Questions go to a language
      model, so don't type anything private. Changes to the sandbox are undone every night.
    </aside>
  );
}
