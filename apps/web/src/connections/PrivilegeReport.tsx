import { useState } from "react";

import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";

type Privileges = components["schemas"]["Privileges"];

/** What the read credential may do. When it can do more than read, the reasons and the script
 * that makes a select-only role. */
export function PrivilegeReport({ privileges }: { privileges: Privileges }) {
  if (privileges.safe) {
    return (
      <p className="rounded-md border border-border bg-card p-3 text-sm">
        <span className="font-medium">{privileges.user}</span> can only read. Good: questions can't
        change data.
      </p>
    );
  }
  return (
    <div className="rounded-md border border-destructive/40 p-3 text-sm">
      <p className="font-medium text-destructive">
        {privileges.user} can do more than read. Questions use this credential, so it should be
        select-only.
      </p>
      <ul className="mt-2 list-disc pl-5">
        {privileges.reasons.map((reason) => (
          <li key={reason}>{reason}</li>
        ))}
      </ul>
      {privileges.fix_script ? <FixScript script={privileges.fix_script} /> : null}
    </div>
  );
}

function FixScript({ script }: { script: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="mt-3">
      <div className="flex items-center justify-between">
        <p className="text-muted-foreground">Run this as an admin to make a select-only role:</p>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => {
            void navigator.clipboard.writeText(script).then(() => {
              setCopied(true);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <pre className="mt-2 overflow-x-auto rounded-md bg-muted p-3 text-xs">{script}</pre>
    </div>
  );
}
