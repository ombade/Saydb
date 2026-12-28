import { useState } from "react";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { type Role, useCreateInvite, useInvites, useWithdrawInvite } from "@/members/queries";

/** The link puts the token after `#`, so opening it sends the token to no server. */
export function inviteLink(token: string, origin: string = window.location.origin): string {
  return `${origin}/join#${token}`;
}

export function Invites() {
  const [role, setRole] = useState<Role>("analyst");
  const create = useCreateInvite();
  const invites = useInvites();
  const withdraw = useWithdrawInvite();
  return (
    <section aria-labelledby="invites" className="flex flex-col gap-3">
      <h2 id="invites" className="font-medium">
        Invite someone
      </h2>
      <div className="flex items-center gap-2 text-sm">
        <label htmlFor="invite-role">Role</label>
        <select
          id="invite-role"
          className="rounded-md border border-input bg-background px-2 py-1"
          value={role}
          onChange={(event) => {
            setRole(event.target.value as Role);
          }}
        >
          <option value="analyst">analyst</option>
          <option value="admin">admin</option>
        </select>
        <Button
          size="sm"
          disabled={create.isPending}
          onClick={() => {
            create.mutate(role);
          }}
        >
          Create invite link
        </Button>
      </div>
      {create.isError ? <ErrorNote error={create.error} /> : null}
      {create.data ? <NewLink token={create.data.token} role={create.data.role} /> : null}
      {invites.isError ? <ErrorNote error={invites.error} /> : null}
      {withdraw.isError ? <ErrorNote error={withdraw.error} /> : null}
      {invites.data && invites.data.length > 0 ? (
        <ul aria-label="Open invites" className="flex flex-col gap-1 text-sm">
          {invites.data.map((invite) => (
            <li key={invite.id} className="flex items-center gap-2">
              <span>
                {invite.role}, expires {new Date(invite.expires_at).toLocaleDateString()}
              </span>
              <Button
                size="sm"
                variant="ghost"
                disabled={withdraw.isPending}
                onClick={() => {
                  withdraw.mutate(invite.id);
                }}
              >
                Withdraw
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

function NewLink({ token, role }: { token: string; role: Role }) {
  const [copied, setCopied] = useState(false);
  const link = inviteLink(token);
  return (
    <div className="flex flex-col gap-1 rounded-md border border-border bg-card p-3 text-sm">
      <label htmlFor="invite-link">Invite link for an {role}</label>
      <div className="flex gap-2">
        <input
          id="invite-link"
          readOnly
          value={link}
          className="h-8 flex-1 rounded-md border border-input bg-muted px-2 font-mono text-xs"
          onFocus={(event) => {
            event.target.select();
          }}
        />
        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            void navigator.clipboard.writeText(link).then(() => {
              setCopied(true);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        Shown once. It works for one person, for seven days. Send it only to the person you mean.
      </p>
    </div>
  );
}
