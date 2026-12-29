import { ArrowRight, Check } from "lucide-react";
import { Link } from "react-router";

import { Button } from "@/components/ui/button";
import type { Connection } from "@/connections/queries";
import { cn } from "@/lib/utils";

interface Step {
  title: string;
  text: string;
  done: boolean;
  action: { label: string; to: string };
}

/** What is left before the first question. Gone once a schema has been read. */
export function FirstSteps({ connections }: { connections: Connection[] }) {
  const [first] = connections;
  if (connections.some((connection) => connection.active_version !== null)) {
    return null;
  }
  const steps: Step[] = [
    {
      title: "Connect a database",
      text: "With a login that can only read. dbsay checks it for you.",
      done: first !== undefined,
      action: { label: "Connect a database", to: "/connections/new" },
    },
    {
      title: "Read its schema",
      text: "So the app knows your tables. It takes a minute or two.",
      done: false,
      action: { label: "Read the schema", to: first ? `/c/${first.id}/schema` : "/connections/new" },
    },
    {
      title: "Ask your first question",
      text: "In your own words. AI is included, no key needed.",
      done: false,
      action: { label: "Ask", to: "/" },
    },
  ];
  const next = steps.findIndex((step) => !step.done);
  return (
    <section aria-labelledby="first-steps" className="flex flex-col gap-4">
      <h2 id="first-steps" className="text-lg font-semibold">
        Three steps to your first answer
      </h2>
      <ol className="grid gap-4 md:grid-cols-3">
        {steps.map(({ title, text, done, action }, index) => (
          <li
            key={title}
            aria-current={index === next ? "step" : undefined}
            className={cn(
              "flex flex-col items-start gap-3 rounded-xl border bg-card p-5 text-sm",
              index === next ? "border-primary/60" : "border-border",
            )}
          >
            <span
              className={cn(
                "flex size-8 items-center justify-center rounded-full font-semibold",
                done ? "bg-success/15 text-success" : "bg-primary/10 text-primary",
              )}
            >
              {done ? <Check aria-hidden className="size-4" /> : <span aria-hidden>{index + 1}</span>}
              {done ? <span className="sr-only">Done</span> : null}
            </span>
            <div>
              <h3 className="text-base font-semibold">{title}</h3>
              <p className="mt-1 text-muted-foreground">{text}</p>
            </div>
            {index === next ? (
              <Button asChild size="sm" className="mt-auto">
                <Link to={action.to}>
                  {action.label}
                  <ArrowRight aria-hidden />
                </Link>
              </Button>
            ) : null}
          </li>
        ))}
      </ol>
    </section>
  );
}
