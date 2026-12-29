import { useIsAdmin } from "@/auth/session";
import { EmptyState } from "@/components/ui/empty-state";
import { Invites } from "@/members/Invites";
import { MembersTable } from "@/members/MembersTable";
import { TablePermissions } from "@/members/TablePermissions";

export function MembersPage() {
  const admin = useIsAdmin();
  return (
    <div className="flex flex-col gap-10">
      <h1 className="text-xl font-semibold">Members</h1>
      {admin ? (
        <>
          <MembersTable />
          <Invites />
          <TablePermissions />
        </>
      ) : (
        <EmptyState title="Only admins manage members.">Ask an admin of your workspace.</EmptyState>
      )}
    </div>
  );
}
