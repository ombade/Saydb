import { Copy } from "lucide-react";

import { IconButton } from "@/components/ui/icon-button";
import { useToast } from "@/components/ui/toast";

export function CopyButton({ text, label, className }: { text: string; label: string; className?: string }) {
  const notify = useToast();
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      notify("Copied");
    } catch {
      // Refused by the browser, or the page isn't on HTTPS or localhost.
      notify("The browser refused to copy", { failed: true });
    }
  };
  return (
    <IconButton label={label} className={className} onClick={() => void copy()}>
      <Copy />
    </IconButton>
  );
}
