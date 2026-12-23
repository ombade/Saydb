import { useIsAdmin } from "@/auth/session";
import { Invites } from "@/members/Invites";
import { MembersTable } from "@/members/MembersTable";
import { TablePermissions } from "@/members/TablePermissions";

export function MembersPage() {
  const admin = useIsAdmin();
  return (
    <div className="flex flex-col gap-8">
      <h1 className="text-xl font-semibold">Members</h1>
      {admin ? (
        <>
          <MembersTable />
          <Invites />
          <TablePermissions />
        </>
      ) : (
        <p className="text-sm text-muted-foreground">Only admins manage members.</p>
      )}
    </div>
  );
}
