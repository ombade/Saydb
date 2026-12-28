import { CircleAlert, CircleCheck } from "lucide-react";
import { createContext, type ReactNode, useCallback, useContext, useRef, useState } from "react";

const SHOWN_MS = 4_000;

interface Toast {
  id: number;
  text: string;
  failed: boolean;
}

type Notify = (text: string, options?: { failed?: boolean }) => void;

const ToastContext = createContext<Notify | null>(null);

/** Short notices such as "Copied". An error someone has to act on belongs on the page. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const notify = useCallback<Notify>((text, options) => {
    const id = nextId.current++;
    setToasts((all) => [...all, { id, text, failed: options?.failed ?? false }]);
    window.setTimeout(() => {
      setToasts((all) => all.filter((toast) => toast.id !== id));
    }, SHOWN_MS);
  }, []);
  return (
    <ToastContext value={notify}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed right-4 bottom-4 z-50 flex flex-col items-end gap-2"
      >
        {toasts.map((toast) => (
          <p
            key={toast.id}
            className="flex animate-enter items-center gap-2 rounded-md border border-border bg-popover px-3 py-2 text-sm shadow-lg"
          >
            {toast.failed ? (
              <CircleAlert aria-hidden className="size-4 text-destructive" />
            ) : (
              <CircleCheck aria-hidden className="size-4 text-success" />
            )}
            {toast.text}
          </p>
        ))}
      </div>
    </ToastContext>
  );
}

export function useToast(): Notify {
  const notify = useContext(ToastContext);
  if (notify === null) {
    throw new Error("useToast needs a ToastProvider above it");
  }
  return notify;
}
