import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Modal } from "@/dashboards/page/Modal";
import { useShareDashboard } from "@/dashboards/queries";

export function SharingDialog({
  id,
  shared,
  onClose,
}: {
  id: string;
  shared: boolean;
  onClose: () => void;
}) {
  const share = useShareDashboard();
  return (
    <Modal
      title={shared ? "Stop sharing?" : "Share with the workspace?"}
      description={
        shared
          ? "Only you will be able to open it. Copies others made stay theirs."
          : "Everyone in the workspace can open it. Each person sees only data from tables they may read. Only you and admins can change it."
      }
      onClose={onClose}
    >
      {share.error ? <ErrorNote error={share.error} /> : null}
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button
          loading={share.isPending}
          onClick={() => {
            share.mutate({ id, shared: !shared }, { onSuccess: onClose });
          }}
        >
          {shared ? "Stop sharing" : "Share"}
        </Button>
      </div>
    </Modal>
  );
}
