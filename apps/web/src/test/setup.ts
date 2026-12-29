import "@testing-library/jest-dom/vitest";

import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// Finding a table row by its accessible name walks every cell in jsdom; on a busy machine that
// takes longer than the default 1 s, and the tests failed though the page was right.
configure({ asyncUtilTimeout: 5_000 });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// jsdom has no matchMedia. Tests run as someone who asked for less motion, unless they stub it.
Object.defineProperty(window, "matchMedia", {
  configurable: true,
  writable: true,
  value: () => Object.assign(new EventTarget(), { matches: true, addListener: vi.fn() }),
});

// jsdom lays nothing out, so it has no scrolling either.
Element.prototype.scrollIntoView = vi.fn();
