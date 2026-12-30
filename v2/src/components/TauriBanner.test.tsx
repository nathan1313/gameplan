/**
 * TauriBanner tests — issue #118.
 *
 * The banner shows a single "preview mode" message when the app runs
 * without a Tauri runtime (i.e., the operator opened it via
 * `pnpm dev`). In Tauri mode, the banner is invisible.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom/vitest";

import { TauriBanner, useTauriMode } from "../components/TauriBanner";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  // Reset the window.__TAURI_INTERNALS__ between tests.
  delete (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
  delete (window as unknown as { __TAURI__?: unknown }).__TAURI__;
});

describe("TauriBanner — preview mode detection", () => {
  it("shows the preview banner when window.__TAURI_INTERNALS__ is absent", async () => {
    // No Tauri globals set — browser preview mode.
    render(
      <TauriBanner>
        <div data-testid="child">hello</div>
      </TauriBanner>,
    );
    const banner = await screen.findByTestId("tauri-preview-banner");
    expect(banner).toBeInTheDocument();
    expect(banner).toHaveTextContent("Preview mode:");
    expect(banner).toHaveTextContent("pnpm tauri dev");
  });

  it("does NOT show the banner when window.__TAURI_INTERNALS__ is set", async () => {
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ = {};
    render(
      <TauriBanner>
        <div data-testid="child">hello</div>
      </TauriBanner>,
    );
    // Banner never appears.
    await waitFor(() => {
      expect(screen.queryByTestId("tauri-preview-banner")).not.toBeInTheDocument();
    });
  });

  it("accepts the legacy window.__TAURI__ flag too", async () => {
    (window as unknown as { __TAURI__?: unknown }).__TAURI__ = {};
    render(
      <TauriBanner>
        <div data-testid="child">hello</div>
      </TauriBanner>,
    );
    await waitFor(() => {
      expect(screen.queryByTestId("tauri-preview-banner")).not.toBeInTheDocument();
    });
  });

  it("renders children regardless of mode", async () => {
    render(
      <TauriBanner>
        <div data-testid="child">page content</div>
      </TauriBanner>,
    );
    expect(screen.getByTestId("child")).toHaveTextContent("page content");
  });
});

describe("TauriBanner — dismiss behavior", () => {
  it("dismisses the banner when the ✕ button is clicked", async () => {
    render(
      <TauriBanner>
        <div data-testid="child">hello</div>
      </TauriBanner>,
    );
    await screen.findByTestId("tauri-preview-banner");
    const dismiss = screen.getByTestId("dismiss-tauri-banner");
    await userEvent.click(dismiss);
    expect(screen.queryByTestId("tauri-preview-banner")).not.toBeInTheDocument();
  });

  it("does not re-show the banner after dismissal", async () => {
    const { rerender } = render(
      <TauriBanner>
        <div data-testid="child">hello</div>
      </TauriBanner>,
    );
    await screen.findByTestId("tauri-preview-banner");
    await userEvent.click(screen.getByTestId("dismiss-tauri-banner"));

    // Re-render the same component — banner should stay hidden.
    rerender(
      <TauriBanner>
        <div data-testid="child">hello</div>
      </TauriBanner>,
    );
    expect(screen.queryByTestId("tauri-preview-banner")).not.toBeInTheDocument();
  });
});

describe("useTauriMode hook", () => {
  it("returns 'preview' in browser mode", async () => {
    function Probe() {
      const mode = useTauriMode();
      return <span data-testid="mode">{mode}</span>;
    }
    render(<Probe />);
    await waitFor(() => {
      expect(screen.getByTestId("mode")).toHaveTextContent("preview");
    });
  });

  it("returns 'tauri' when window.__TAURI_INTERNALS__ is set", async () => {
    (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ = {};
    function Probe() {
      const mode = useTauriMode();
      return <span data-testid="mode">{mode}</span>;
    }
    render(<Probe />);
    await waitFor(() => {
      expect(screen.getByTestId("mode")).toHaveTextContent("tauri");
    });
  });
});
