/** Prints the dashboard, or saves it as a PDF from the browser's dialog. The light colours stay
 * until the dialog closes. */
export async function printDashboard(root: HTMLElement): Promise<void> {
  root.dataset.printing = "";
  const restoreTheme = lightTheme();
  // Two frames: one for the new width, one for the charts that measured it.
  await nextFrame();
  await nextFrame();
  window.addEventListener(
    "afterprint",
    () => {
      delete root.dataset.printing;
      restoreTheme();
    },
    { once: true },
  );
  window.print();
}

/** Ctrl+P skips our button, but dark cards would waste the ink all the same. */
export function lightOnPaper(): () => void {
  let restore: (() => void) | null = null;
  const before = () => {
    restore = lightTheme();
  };
  const after = () => {
    restore?.();
    restore = null;
  };
  window.addEventListener("beforeprint", before);
  window.addEventListener("afterprint", after);
  return () => {
    window.removeEventListener("beforeprint", before);
    window.removeEventListener("afterprint", after);
  };
}

function lightTheme(): () => void {
  const page = document.documentElement;
  const chosen = page.dataset.theme;
  page.dataset.theme = "light";
  return () => {
    if (chosen !== undefined) {
      page.dataset.theme = chosen;
    }
  };
}

const nextFrame = () =>
  new Promise<void>((resolve) => {
    requestAnimationFrame(() => {
      resolve();
    });
  });
