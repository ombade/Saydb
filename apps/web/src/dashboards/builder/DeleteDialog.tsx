import { ErrorNote } from "@/components/ErrorNote";
import { Button } from "@/components/ui/button";
import { Modal } from "@/dashboards/builder/Modal";
import { useDeleteDashboard } from "@/dashboards/queries";
import type { DashboardSummary } from "@/dashboards/types";

export function DeleteDialog({
  dashboard,
  returnFocus,
  onClose,
}: {
  dashboard: DashboardSummary | null;
  returnFocus: () => HTMLElement | null;
  onClose: () => void;
}) {
  const remove = useDeleteDashboard();
  const close = () => {
    remove.reset();
    onClose();
  };
  return (
    <Modal
      open={dashboard !== null}
      onOpenChange={(open) => {
        if (!open) {
          close();
        }
      }}
      title={`Delete “${dashboard?.title ?? ""}”?`}
      description={
        dashboard?.shared
          ? "It goes away for everyone in the workspace and can't be brought back."
          : "It can't be brought back."
      }
      returnFocus={returnFocus}
    >
      {remove.error ? <ErrorNote error={remove.error} /> : null}
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={close}>
          Keep
        </Button>
        <Button
          variant="destructive"
          loading={remove.isPending}
          onClick={() => {
            if (dashboard) {
              remove.mutate(dashboard.id, { onSuccess: close });
            }
          }}
        >
          Delete
        </Button>
      </div>
    </Modal>
  );
}
