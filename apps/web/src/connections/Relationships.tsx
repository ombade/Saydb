import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { type Relationship, useDecideRelationship } from "@/connections/knowledge";

/** Inferred relationships are in view, as they are the ones an admin decides on. Declared ones
 * come from the database, can't be changed here, and are folded away. */
export function Relationships({
  connectionId,
  relationships,
  editable,
}: {
  connectionId: string;
  relationships: Relationship[];
  editable: boolean;
}) {
  const decide = useDecideRelationship(connectionId);
  const inferred = relationships.filter(({ kind }) => kind === "inferred");
  const declared = relationships.filter(({ kind }) => kind !== "inferred");
  const table = (links: Relationship[]) => (
    <LinkTable
      links={links}
      editable={editable}
      busy={decide.isPending}
      onDecide={(id, confirmed) => {
        decide.mutate({ id, confirmed });
      }}
    />
  );
  return (
    <section aria-labelledby="relationships">
      <h2 id="relationships" className="mb-2 text-lg font-semibold">
        Relationships ({relationships.length})
      </h2>
      {decide.isError ? <ErrorNote error={decide.error} /> : null}
      {inferred.length > 0 ? table(inferred) : null}
      {declared.length > 0 ? (
        <details className="mt-3 rounded-xl border border-border bg-card text-sm">
          <summary className="px-4 py-3">{declared.length} declared in the database</summary>
          <div className="border-t border-border px-4 py-2">{table(declared)}</div>
        </details>
      ) : null}
    </section>
  );
}

function LinkTable({
  links,
  editable,
  busy,
  onDecide,
}: {
  links: Relationship[];
  editable: boolean;
  busy: boolean;
  onDecide: (id: string, confirmed: boolean) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-muted-foreground">
          <tr>
            <th className="py-1 font-medium">From</th>
            <th className="py-1 font-medium">To</th>
            <th className="py-1 font-medium">Kind</th>
            <th className="py-1 font-medium">Decision</th>
          </tr>
        </thead>
        <tbody>
          {links.map((link) => {
            const name = `${link.source}(${link.source_columns.join(", ")}) to ${link.target}(${link.target_columns.join(", ")})`;
            return (
              <tr key={link.id} aria-label={name} className="border-t border-border">
                <td className="py-1">
                  {link.source}.{link.source_columns.join(", ")}
                </td>
                <td className="py-1">
                  {link.target}.{link.target_columns.join(", ")}
                </td>
                <td className="py-1 text-muted-foreground">
                  {link.kind === "inferred"
                    ? `inferred, ${Math.round(link.confidence * 100).toString()}% sure`
                    : link.kind}
                </td>
                <td className="py-1">
                  {link.kind === "inferred" ? (
                    <Decision
                      link={link}
                      editable={editable}
                      busy={busy}
                      onDecide={(confirmed) => {
                        onDecide(link.id, confirmed);
                      }}
                    />
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Decision({
  link,
  editable,
  busy,
  onDecide,
}: {
  link: Relationship;
  editable: boolean;
  busy: boolean;
  onDecide: (confirmed: boolean) => void;
}) {
  const state =
    link.confirmed === null ? "not decided" : link.confirmed ? "confirmed" : "removed";
  if (!editable) {
    return <span className="text-xs text-muted-foreground">{state}</span>;
  }
  return (
    <div className="flex items-center gap-1">
      <span className="mr-1 text-xs text-muted-foreground">{state}</span>
      {link.confirmed === true ? null : (
        <Button
          variant="ghost"
          size="sm"
          disabled={busy}
          onClick={() => {
            onDecide(true);
          }}
        >
          Confirm
        </Button>
      )}
      {link.confirmed === false ? null : (
        <Button
          variant="ghost"
          size="sm"
          disabled={busy}
          onClick={() => {
            onDecide(false);
          }}
        >
          Remove
        </Button>
      )}
    </div>
  );
}
