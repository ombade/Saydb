import { fireEvent, render } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import { hueFor } from "@/play/hue";
import { Mascot } from "@/play/Mascot";
import { celebrate } from "@/play/motion";

function preferStill(still: boolean) {
  vi.stubGlobal("matchMedia", () => ({ matches: still }));
}

test("the mascot looks towards the mouse", () => {
  preferStill(false);
  const { container } = render(<Mascot />);
  const svg = container.querySelector("svg");

  fireEvent.pointerMove(window, { clientX: 500, clientY: 0 });

  expect(svg?.style.getPropertyValue("--look-x")).toBe("3px");
});

test("with reduced motion the mascot stays still and nothing bursts", () => {
  preferStill(true);
  const { container } = render(<Mascot />);
  const svg = container.querySelector("svg");

  fireEvent.pointerMove(window, { clientX: 500, clientY: 0 });
  const before = document.body.childElementCount;
  celebrate(container);

  expect(svg?.style.getPropertyValue("--look-x")).toBe("");
  expect(document.body.childElementCount).toBe(before);
});

test("a name keeps its colour", () => {
  expect(hueFor("Pagila")).toBe(hueFor("Pagila"));
});
