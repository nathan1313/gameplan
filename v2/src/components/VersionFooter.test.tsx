/**
 * Tests for the #154 version footer.
 *
 * We verify:
 *  - appVersion() falls back to the Vite-defined constant when
 *    not running inside Tauri (the jsdom default).
 *  - appVersion() returns the value from window.__TAURI_INTERNALS__
 *    when it is set (the Tauri runtime path).
 *  - VersionFooter renders the resolved version and caches it in
 *    localStorage for instant subsequent mounts.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import VersionFooter from "./VersionFooter";
import { appVersion } from "../lib/versionLoader";

describe("appVersion loader (#154)", () => {
  beforeEach(() => {
    localStorage.clear();
    delete (window as unknown as {
      __TAURI_INTERNALS__?: unknown;
    }).__TAURI_INTERNALS__;
  });

  afterEach(() => {
    cleanup();
  });

  it("returns the Vite fallback when not running in Tauri", async () => {
    const v = await appVersion();
    // The Vite define bakes in the pyproject.toml version (0.1.0).
    expect(v).toMatch(/^\d+\.\d+\.\d+/);
  });

  it("returns the value from Tauri when window.__TAURI_INTERNALS__ is set", async () => {
    (window as unknown as {
      __TAURI_INTERNALS__?: { invoke: (cmd: string) => Promise<unknown> };
    }).__TAURI_INTERNALS__ = {
      invoke: async (cmd: string) => {
        if (cmd === "app_version") return "0.7.3-from-tauri";
        throw new Error(`unexpected command ${cmd}`);
      },
    };
    const v = await appVersion();
    expect(v).toBe("0.7.3-from-tauri");
  });

  it("falls back when Tauri returns 'unknown'", async () => {
    (window as unknown as {
      __TAURI_INTERNALS__?: { invoke: (cmd: string) => Promise<unknown> };
    }).__TAURI_INTERNALS__ = {
      invoke: async (cmd: string) => {
        if (cmd === "app_version") return "unknown";
        throw new Error(`unexpected command ${cmd}`);
      },
    };
    const v = await appVersion();
    expect(v).toMatch(/^\d+\.\d+\.\d+/);
  });
});

describe("VersionFooter component (#154)", () => {
  beforeEach(() => {
    localStorage.clear();
    delete (window as unknown as {
      __TAURI_INTERNALS__?: unknown;
    }).__TAURI_INTERNALS__;
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders a 'gameplan <version>' footer with the Vite fallback version", async () => {
    render(<VersionFooter />);
    const footer = await screen.findByTestId("version-footer");
    await waitFor(() => {
      expect(footer.getAttribute("data-version")).toMatch(/^\d+\.\d+\.\d+/);
    });
    expect(footer.textContent).toMatch(/^gameplan \d+\.\d+\.\d+/);
  });

  it("caches the resolved version in localStorage", async () => {
    render(<VersionFooter />);
    await waitFor(() => {
      const stored = localStorage.getItem("gameplan:version");
      expect(stored).toMatch(/^\d+\.\d+\.\d+/);
    });
  });

  it("uses the cached version on a second mount without re-fetching", async () => {
    localStorage.setItem("gameplan:version", "0.5.0-cached");
    render(<VersionFooter />);
    const footer = screen.getByTestId("version-footer");
    expect(footer.getAttribute("data-version")).toBe("0.5.0-cached");
    expect(footer.textContent).toBe("gameplan 0.5.0-cached");
  });

  it("renders the Tauri-reported version when running inside Tauri", async () => {
    (window as unknown as {
      __TAURI_INTERNALS__?: { invoke: (cmd: string) => Promise<unknown> };
    }).__TAURI_INTERNALS__ = {
      invoke: async (cmd: string) => {
        if (cmd === "app_version") return "1.2.3-tauri";
        throw new Error(`unexpected command ${cmd}`);
      },
    };
    render(<VersionFooter />);
    await waitFor(() => {
      const footer = screen.getByTestId("version-footer");
      expect(footer.getAttribute("data-version")).toBe("1.2.3-tauri");
      expect(footer.textContent).toBe("gameplan 1.2.3-tauri");
    });
  });
});
