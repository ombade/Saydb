/** A section the navigation already links to, whose page comes in a later task. */
export function PendingPage({ title }: { title: string }) {
  return (
    <section>
      <h1 className="text-xl font-semibold">{title}</h1>
      <p className="mt-4 text-sm text-muted-foreground">This page isn't built yet.</p>
    </section>
  );
}
