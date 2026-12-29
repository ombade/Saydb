import { Shield, UserMinus, UserRound } from "lucide-react";
import { useState } from "react";

import { useMe } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { RowAction, RowMenu } from "@/components/ui/row-menu";
import { useToast } from "@/components/ui/toast";
import { type Member, type Role, useChangeRole, useMembers, useRemoveMember } from "@/members/queries";

/** Everyone in the workspace, with their role. The API keeps at least one admin. */
export function MembersTable() {
  const members = useMembers();
  const changeRole = useChangeRole();
  const remove = useRemoveMember();
  const notify = useToast();
  const me = useMe().data;
  return (
    <section aria-labelledby="members" className="flex flex-col gap-3">
      <div>
        <h2 id="members" className="text-lg font-semibold">
          People{members.data ? ` (${members.data.length})` : ""}
        </h2>
        <p className="text-sm text-muted-foreground">Admins see and manage everything. Analysts ask about the tables you give them.</p>
      </div>
      {members.isError ? <ErrorNote error={members.error} /> : null}
      {changeRole.isError ? <ErrorNote error={changeRole.error} /> : null}
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      <div className="relative overflow-x-auto rounded-lg border border-border bg-card">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-border text-xs text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">Name</th>
              <th className="px-4 py-2 font-medium">Role</th>
              <th className="px-4 py-2 font-medium">Joined</th>
              <th className="px-4 py-2">
                <span className="sr-only">Actions</span>
              </th>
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
                  changeRole.mutate(
                    { userId: member.user_id, role },
                    {
                      onSuccess: () => {
                        notify(`${nameOf(member)} is now an ${role}`);
                      },
                    },
                  );
                }}
                onRemove={() => {
                  remove.mutate(member.user_id, {
                    onSuccess: () => {
                      notify(`${nameOf(member)} was removed`);
                    },
                  });
                }}
              />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function nameOf(member: Member): string {
  return member.name ?? member.user_id;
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
  const name = nameOf(member);
  const other: Role = member.role === "admin" ? "analyst" : "admin";
  return (
    <tr aria-label={name} className="border-t border-border first:border-t-0">
      <td className="px-4 py-3">
        <span className="flex items-center gap-3">
          <Avatar name={name} />
          <span>
            {name}
            {you ? <span className="ml-1 text-muted-foreground">(you)</span> : null}
          </span>
        </span>
      </td>
      <td className="px-4 py-3">
        <Badge tone={member.role === "admin" ? "accent" : "neutral"}>
          {member.role === "admin" ? <Shield aria-hidden /> : <UserRound aria-hidden />}
          {member.role}
        </Badge>
      </td>
      <td className="px-4 py-3 whitespace-nowrap text-muted-foreground">{new Date(member.joined_at).toLocaleDateString()}</td>
      <td className="px-4 py-3 text-right">
        {confirming ? (
          <span role="group" aria-label={`Remove ${name}?`} className="flex animate-enter items-center justify-end gap-1">
            <Button
              size="sm"
              variant="destructive"
              autoFocus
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
          <RowMenu label={`Actions for ${name}`}>
            <RowAction
              disabled={busy}
              onSelect={() => {
                onRole(other);
              }}
            >
              {other === "admin" ? <Shield aria-hidden /> : <UserRound aria-hidden />}
              Make {other}
            </RowAction>
            <RowAction
              danger
              disabled={busy}
              onSelect={() => {
                setConfirming(true);
              }}
            >
              <UserMinus aria-hidden />
              Remove…
            </RowAction>
          </RowMenu>
        )}
      </td>
    </tr>
  );
}
