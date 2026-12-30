/**
 * RunRow.test.tsx — cancel button visibility and behavior (#79).
 */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunRow } from "./RunRow";
import type { Run } from "../lib/types";

vi.mock("../lib/runsLoader", () => ({
  cancelRun: vi.fn(),
}));

// Tauri's WKWebView swallows JS dialogs, so the cancel confirmation
// is now routed through @tauri-apps/plugin-dialog's `ask` (#163).
// jsdom has neither, and tests need to control the response.
const askMock = vi.fn();
vi.mock("@tauri-apps/plugin-dialog", () => ({
  ask: (...args: unknown[]) => askMock(...args),
}));

import { cancelRun } from "../lib/runsLoader";
const cancelRunMock = vi.mocked(cancelRun);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function makeRun(status: string): Run {
  return {
    run_id: "abcd1234efgh5678",
    project: "example/project",
    ticket_id: 42,
    status,
    cost_usd: 0.042,
    started_at: "2026-09-09T12:34:56Z",
    ended_at: null,
    plan_name: "example-default",
    branch: null,
    pr_url: null,
    error: null,
  };
}

function renderRow(status: string) {
  // RunRow renders a <tr>; wrap in table structure for valid DOM.
  return render(
    <MemoryRouter>
      <table>
        <tbody>
          <RunRow run={makeRun(status)} />
        </tbody>
      </table>
    </MemoryRouter>,
  );
}

describe("RunRow cancel button", () => {
  beforeEach(() => {
    // `ask` resolves to true by default — most tests want the user
    // to accept the destructive action. The decline test overrides.
    askMock.mockResolvedValue(true);
  });

  it("shows the Cancel button only for running runs", () => {
    renderRow("running");
    expect(screen.getByTestId("cancel-run")).toBeInTheDocument();
  });

  it("hides the Cancel button for terminal runs", () => {
    for (const status of ["completed", "failed", "cancelled", "needs-human"]) {
      cleanup();
      renderRow(status);
      expect(screen.queryByTestId("cancel-run")).toBeNull();
    }
  });

  it("shows cancelling... for cancel_requested runs", () => {
    renderRow("cancel_requested");
    expect(screen.queryByTestId("cancel-run")).toBeNull();
    expect(screen.getByTestId("cancel-pending")).toHaveTextContent("cancelling...");
  });

  it("clicking Cancel calls cancelRun with the full run_id", async () => {
    cancelRunMock.mockResolvedValue(true);
    renderRow("running");
    fireEvent.click(screen.getByTestId("cancel-run"));
    await waitFor(() => {
      expect(cancelRunMock).toHaveBeenCalledWith("abcd1234efgh5678");
    });
  });

  it("does nothing when the operator declines the confirm", async () => {
    askMock.mockResolvedValueOnce(false);
    renderRow("running");
    fireEvent.click(screen.getByTestId("cancel-run"));
    // Microtask flush — `ask` is awaited, so give the microtask
    // queue a chance to drain.
    await waitFor(() => {
      expect(askMock).toHaveBeenCalled();
    });
    expect(cancelRunMock).not.toHaveBeenCalled();
  });

  it("gates the destructive call on the dialog result (#163)", async () => {
    cancelRunMock.mockResolvedValue(true);
    // First click: confirm. Second click (after re-render): decline.
    // The destructive action should fire exactly once.
    askMock.mockResolvedValueOnce(true);
    renderRow("running");
    fireEvent.click(screen.getByTestId("cancel-run"));
    await waitFor(() => {
      expect(cancelRunMock).toHaveBeenCalledTimes(1);
    });
    askMock.mockResolvedValueOnce(false);
    fireEvent.click(screen.getByTestId("cancel-run"));
    // Wait for the ask to be invoked; cancel count must NOT grow.
    await waitFor(() => {
      expect(askMock).toHaveBeenCalledTimes(2);
    });
    expect(cancelRunMock).toHaveBeenCalledTimes(1);
  });

  it("shows an inline error when cancelRun reports the run already finished", async () => {
    cancelRunMock.mockResolvedValue(false);
    renderRow("running");
    fireEvent.click(screen.getByTestId("cancel-run"));
    await waitFor(() => {
      expect(screen.getByTestId("cancel-error")).toHaveTextContent(
        "run already finished",
      );
    });
  });
});
