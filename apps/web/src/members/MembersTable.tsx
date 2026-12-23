import { useState } from "react";

import { useMe } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { type Member, type Role, useChangeRole, useMembers, useRemoveMember } from "@/members/queries";

/** Everyone in the workspace, with their role. The API keeps at least one admin. */
export function MembersTable() {
  const members = useMembers();
  const changeRole = useChangeRole();
  const remove = useRemoveMember();
  const me = useMe().data;
  return (
    <section aria-labelledby="members" className="flex flex-col gap-2">
      <h2 id="members" className="font-medium">
        Members
      </h2>
      {members.isError ? <ErrorNote error={members.error} /> : null}
      {changeRole.isError ? <ErrorNote error={changeRole.error} /> : null}
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-muted-foreground">
          <tr>
            <th className="py-1 font-medium">Name</th>
            <th className="py-1 font-medium">Role</th>
            <th className="py-1 font-medium">Joined</th>
            <th className="py-1" />
          </tr>
        </thead>
        <tbody>
          {members.data?.map((member) => (
            <MemberRow
              key={member.user_id}
              member={member}
              you={member.user_id === me?.user_id}
              busy={changeRole.isPending || remove.isPending}
              onRole={(role) => {
                changeRole.mutate({ userId: member.user_id, role });
              }}
              onRemove={() => {
                remove.mutate(member.user_id);
              }}
            />
          ))}
        </tbody>
      </table>
    </section>
  );
}

function MemberRow({
  member,
  you,
  busy,
  onRole,
  onRemove,
}: {
  member: Member;
  you: boolean;
  busy: boolean;
  onRole: (role: Role) => void;
  onRemove: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const name = member.name ?? member.user_id;
  return (
    <tr aria-label={name} className="border-t border-border">
      <td className="py-2">
        {name}
        {you ? <span className="ml-1 text-muted-foreground">(you)</span> : null}
      </td>
      <td className="py-2">
        <select
          aria-label={`Role of ${name}`}
          className="rounded-md border border-input bg-background px-2 py-1"
          value={member.role}
          disabled={busy}
          onChange={(event) => {
            onRole(event.target.value as Role);
          }}
        >
          <option value="admin">admin</option>
          <option value="analyst">analyst</option>
        </select>
      </td>
      <td className="py-2 text-muted-foreground">{new Date(member.joined_at).toLocaleDateString()}</td>
      <td className="py-2 text-right">
        {confirming ? (
          <span className="flex justify-end gap-1">
            <Button
              size="sm"
              variant="destructive"
              disabled={busy}
              onClick={() => {
                setConfirming(false);
                onRemove();
              }}
            >
              Remove {name}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setConfirming(false);
              }}
            >
              Keep
            </Button>
          </span>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Remove ${name}…`}
            onClick={() => {
              setConfirming(true);
            }}
          >
            Remove
          </Button>
        )}
      </td>
    </tr>
  );
}
