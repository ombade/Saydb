import { createContext, use } from "react";

/** The element that goes full screen. Menus and dialogs open inside it, because the browser shows
 * nothing outside the full-screen element. */
export const PageRoot = createContext<HTMLElement | null>(null);

export const usePageRoot = () => use(PageRoot);
