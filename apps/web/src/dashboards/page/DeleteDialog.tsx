import { useNavigate } from "react-router";

import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Modal } from "@/dashboards/page/Modal";
import { useDeleteDashboard } from "@/dashboards/queries";

export function DeleteDialog({
  id,
  title,
  shared,
  onDeleted,
  onClose,
}: {
  id: string;
  title: string;
  shared: boolean;
  onDeleted: () => void;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const remove = useDeleteDashboard();
  const confirm = async () => {
    try {
      await remove.mutateAsync(id);
    } catch {
      return; // shown below as remove.error
    }
    onDeleted();
    await navigate("/dashboards");
  };
  return (
    <Modal
      title={`Delete “${title}”?`}
      description={
        shared
          ? "It goes away for everyone in the workspace and can't be brought back."
          : "It can't be brought back."
      }
      onClose={onClose}
    >
      {remove.error ? <ErrorNote error={remove.error} /> : null}
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Keep
        </Button>
        <Button variant="destructive" loading={remove.isPending} onClick={() => void confirm()}>
          Delete
        </Button>
      </div>
    </Modal>
  );
}
