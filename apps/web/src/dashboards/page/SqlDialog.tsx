import { Link } from "react-router";

import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { Modal } from "@/dashboards/page/Modal";
import { SqlCode } from "@/sql/SqlCode";

export function SqlDialog({
  title,
  sql,
  connectionId,
  onClose,
}: {
  title: string;
  sql: string;
  connectionId: string;
  onClose: () => void;
}) {
  return (
    <Modal wide title={title} description="The query behind this chart, as it ran." onClose={onClose}>
      <div className="relative rounded-lg border border-border bg-muted/50">
        <SqlCode sql={sql} className="p-4 pr-14" />
        <CopyButton text={sql} label="Copy the SQL" className="absolute top-2 right-2" />
      </div>
      <Button asChild variant="secondary" className="self-end">
        <Link to={`/c/${connectionId}/sql`} state={{ sql }}>
          Open in SQL editor
        </Link>
      </Button>
    </Modal>
  );
}
