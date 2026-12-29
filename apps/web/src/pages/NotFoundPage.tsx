import { Link } from "react-router";

import { EmptyState } from "@/components/ui/empty-state";

/** An address that leads nowhere. */
export function NotFoundPage() {
  return (
    <section>
      <h1 className="sr-only">Page not found</h1>
      <EmptyState
        mood="puzzled"
        title="There is no page here."
        action={
          <Link to="/" className="underline">
            Go to your connections
          </Link>
        }
      >
        The link may be old, or mistyped.
      </EmptyState>
    </section>
  );
}
