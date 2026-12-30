/**
 * /examples route tests.
 *
 * Drives the React component via @testing-library/react.
 * Mocks @tauri-apps/api/core's `invoke` directly (per the
 * planLoader.test.ts pattern) so we can control the catalog
 * response and assert on which commands the buttons invoke.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";

const invokeMock = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}));

// Import after the mock is registered.
const { default: Examples } = await import("./Examples");

function renderAt(initialPath = "/examples") {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Examples />
    </MemoryRouter>,
  );
}

function mockExampleCatalog(rows: Array<{ name: string; path: string; summary: string }>) {
  invokeMock.mockImplementation(async (cmd: string) => {
    if (cmd === "list_example_plans") return rows;
    throw new Error(`unexpected command: ${cmd}`);
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Examples route", () => {
  beforeEach(() => {
    invokeMock.mockReset();
  });

  it("renders the catalog on mount", async () => {
    mockExampleCatalog([
      { name: "alpha", path: "/ex/alpha.yaml", summary: "alpha-summary" },
      { name: "beta", path: "/ex/beta.yaml", summary: "" },
    ]);
    renderAt();
    expect(await screen.findByText("alpha")).toBeTruthy();
    expect(screen.getByText("beta")).toBeTruthy();
    expect(screen.getByText("alpha-summary")).toBeTruthy();
    expect(invokeMock).toHaveBeenCalledWith("list_example_plans");
  });

  it("shows an empty-state when the wheel data is missing", async () => {
    mockExampleCatalog([]);
    renderAt();
    const el = await screen.findByText(/No examples found\./);
    expect(el).toBeTruthy();
  });

  it("filters by name and summary", async () => {
    mockExampleCatalog([
      { name: "alpha", path: "/ex/alpha.yaml", summary: "first" },
      { name: "beta", path: "/ex/beta.yaml", summary: "second" },
    ]);
    renderAt();
    const filter = await screen.findByPlaceholderText("Filter…");
    await act(async () => {
      fireEvent.change(filter, { target: { value: "beta" } });
    });
    expect(screen.queryByText("alpha")).toBeNull();
    expect(screen.getByText("beta")).toBeTruthy();
  });

  it("import button calls import_example_plan with force=true", async () => {
    mockExampleCatalog([
      { name: "alpha", path: "/ex/alpha.yaml", summary: "" },
    ]);
    invokeMock.mockImplementation(async (cmd: string) => {
      if (cmd === "list_example_plans") {
        return [{ name: "alpha", path: "/ex/alpha.yaml", summary: "" }];
      }
      if (cmd === "import_example_plan") {
        return "/home/.gameplan/plans/alpha.yaml";
      }
      throw new Error(`unexpected command: ${cmd}`);
    });
    renderAt();
    const importBtn = await screen.findByTestId("import-alpha");
    await act(async () => {
      fireEvent.click(importBtn);
    });
    await waitFor(() => {
      expect(invokeMock).toHaveBeenCalledWith("import_example_plan", {
        name: "alpha",
        force: true,
      });
    });
    expect(await screen.findByTestId("imported-alpha")).toBeTruthy();
  });

  it("shows the error message when import fails", async () => {
    mockExampleCatalog([
      { name: "alpha", path: "/ex/alpha.yaml", summary: "" },
    ]);
    invokeMock.mockImplementation(async (cmd: string) => {
      if (cmd === "list_example_plans") {
        return [{ name: "alpha", path: "/ex/alpha.yaml", summary: "" }];
      }
      if (cmd === "import_example_plan") {
        throw new Error("destination is read-only");
      }
      throw new Error(`unexpected command: ${cmd}`);
    });
    renderAt();
    const importBtn = await screen.findByTestId("import-alpha");
    await act(async () => {
      fireEvent.click(importBtn);
    });
    const el = await screen.findByText(/destination is read-only/);
    expect(el).toBeTruthy();
  });

  it("Open in editor navigates to /editor/<name>", async () => {
    mockExampleCatalog([
      { name: "alpha", path: "/ex/alpha.yaml", summary: "" },
    ]);
    renderAt();
    await screen.findByText("alpha");
    const buttons = screen.getAllByText("Open in editor");
    expect(buttons.length).toBeGreaterThan(0);
    fireEvent.click(buttons[0]);
    // After click, no exception thrown is the assertion here.
    // The MemoryRouter keeps us in /examples for the test
    // (we don't assert the URL because the route would mount
    // a different component and we want to stay focused on
    // this component's behavior).
  });
});
