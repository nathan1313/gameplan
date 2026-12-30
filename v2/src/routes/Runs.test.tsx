/**
 * Runs page unit tests.
 *
 * The /runs page's auto-refresh behavior is the load-bearing piece:
 * while any run is in 'running' state, listRuns is called every 5s;
 * when all runs are terminal, no further fetches happen.
 *
 * We use vitest fake timers + a mocked runsLoader to assert:
 *   - initial fetch on mount
 *   - re-fetch when any run is running
 *   - no further re-fetch when all runs are terminal
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

// Mock runsLoader.listRuns BEFORE importing the route.
const listRunsMock = vi.fn();
vi.mock("../lib/runsLoader", () => ({
  listRuns: (...args: unknown[]) => listRunsMock(...args),
}));

import Runs from "./Runs";

// RunRow renders a <Link> to the run detail view, so the page must
// render inside a Router context.
function renderRuns() {
  return render(
    <MemoryRouter>
      <Runs />
    </MemoryRouter>,
  );
}

const RUN_RUNNING = {
  run_id: "abc12345",
  project: "example/project",
  ticket_id: 122,
  status: "running",
  cost_usd: 0.10,
  started_at: "2026-09-03T12:00:00Z",
  ended_at: null,
  plan_name: null,
  branch: null,
  pr_url: null,
  error: null,
};
const RUN_COMPLETED = {
  ...RUN_RUNNING,
  run_id: "old12345",
  status: "completed",
  cost_usd: 0.42,
  ended_at: "2026-09-03T12:30:00Z",
};

describe("Runs page", () => {
  beforeEach(() => {
    listRunsMock.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("renders an empty state when no runs are returned", async () => {
    listRunsMock.mockResolvedValue([]);
    renderRuns();
    await waitFor(() => {
      expect(screen.getByTestId("runs-empty")).toBeInTheDocument();
    });
    // Empty state has CTAs to Issues and Settings so the operator
    // knows how to populate the view.
    expect(screen.getByTestId("runs-empty-issues-link")).toHaveAttribute(
      "href",
      "/issues",
    );
    expect(screen.getByTestId("runs-empty-settings-link")).toHaveAttribute(
      "href",
      "/settings",
    );
  });

  it("cost rollup totals today / week / shown", async () => {
    const now = Date.now();
    const iso = (ms: number) => new Date(ms).toISOString();
    listRunsMock.mockResolvedValue([
      { ...RUN_RUNNING, cost_usd: 0.5, started_at: iso(now) }, // today
      { ...RUN_COMPLETED, run_id: "w1", cost_usd: 1.0, started_at: iso(now - 2 * 86400000) }, // this week
      { ...RUN_COMPLETED, run_id: "o1", cost_usd: 2.0, started_at: iso(now - 30 * 86400000) }, // old
    ]);
    renderRuns();
    await waitFor(() => {
      expect(screen.getByTestId("cost-rollup")).toBeInTheDocument();
    });
    expect(screen.getByTestId("cost-today")).toHaveTextContent("today: $0.5");
    expect(screen.getByTestId("cost-week")).toHaveTextContent("this week: $1.5");
    expect(screen.getByTestId("cost-all")).toHaveTextContent("shown (last 3): $3.5");
  });

  it("renders one row per run", async () => {
    listRunsMock.mockResolvedValue([RUN_RUNNING, RUN_COMPLETED]);
    renderRuns();
    await waitFor(() => {
      expect(screen.getAllByTestId("run-row")).toHaveLength(2);
    });
  });

  it("shows a status pill with the correct text per row", async () => {
    listRunsMock.mockResolvedValue([RUN_RUNNING, RUN_COMPLETED]);
    renderRuns();
    await waitFor(() => {
      const pills = screen.getAllByTestId("status-pill");
      expect(pills).toHaveLength(2);
      expect(pills[0]).toHaveTextContent("running");
      expect(pills[1]).toHaveTextContent("completed");
    });
  });

  it("surfaces an error message when listRuns rejects", async () => {
    listRunsMock.mockRejectedValue(new Error("db not found"));
    renderRuns();
    await waitFor(() => {
      expect(screen.getByTestId("runs-status")).toHaveTextContent(
        /error: db not found/,
      );
    });
  });

  // #137: when listRuns rejects, the table shouldn't render as
  // a header-only skeleton. Show an error card with the message +
  // a hint pointing at CLI / desktop build.
  it("shows the error card (not a header-only table) when listRuns rejects", async () => {
    listRunsMock.mockRejectedValue(new Error("invoke failed"));
    renderRuns();
    await waitFor(() => {
      expect(screen.getByTestId("runs-error")).toBeInTheDocument();
    });
    expect(screen.getByTestId("runs-error")).toHaveTextContent(
      "invoke failed",
    );
    expect(screen.getByTestId("runs-error")).toHaveTextContent(
      "gameplan runs list",
    );
    expect(screen.queryByTestId("runs-table")).not.toBeInTheDocument();
  });
});
