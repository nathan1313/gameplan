/**
 * StatusPill unit tests.
 *
 * The mapping is the load-bearing piece: any future refactor of the
 * color convention must update these tests, so the convention is
 * pinned in code as well as in the spec.
 */

import { afterEach, describe, expect, it } from "vitest";
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from "@testing-library/react";

import { StatusPill } from "./StatusPill";

// Auto-clean the DOM between tests so each render starts fresh.
afterEach(() => {
  cleanup();
});

describe("StatusPill", () => {
  it.each([
    ["running", "bg-blue-500"],
    ["completed", "bg-green-500"],
    ["failed", "bg-red-500"],
    ["needs-human", "bg-yellow-500"],
  ])("renders %s with the %s color", (status, color) => {
    const { container } = render(<StatusPill status={status} />);
    // Use container-scoped query so we don't get tripped up by other
    // test runs in the same suite. (StatusPill is the only element
    // here, so getByTestId works, but container.firstChild is more
    // robust.)
    const pill = container.querySelector(
      '[data-testid="status-pill"]',
    ) as HTMLElement;
    expect(pill).not.toBeNull();
    expect(pill).toHaveTextContent(status);
    expect(pill.className).toContain(color);
  });

  it("falls back to gray for unknown statuses", () => {
    const { container } = render(<StatusPill status="pending-rebase" />);
    const pill = container.querySelector(
      '[data-testid="status-pill"]',
    ) as HTMLElement;
    expect(pill.className).toContain("bg-slate-500");
  });
});