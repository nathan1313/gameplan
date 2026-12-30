/**
 * RunDetail page unit tests.
 *
 * Covers the #51 acceptance criteria: attempt list renders from
 * listStepResults, raw_output expands/collapses per attempt, and
 * the empty state explains pre-step_results runs.
 *
 * The loader is mocked at the module boundary (vi.mock) — the
 * Tauri invoke layer is not available under jsdom.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";

const listStepResultsMock = vi.fn();
vi.mock("../lib/stepResultsLoader", () => ({
  listStepResults: (...args: unknown[]) => listStepResultsMock(...args),
}));

const listRunsMock = vi.fn();
const cancelRunMock = vi.fn();
vi.mock("../lib/runsLoader", () => ({
  listRuns: (...args: unknown[]) => listRunsMock(...args),
  cancelRun: (...args: unknown[]) => cancelRunMock(...args),
}));

// Tauri's WKWebView swallows JS dialogs, so the cancel confirmation
// is now routed through @tauri-apps/plugin-dialog's `ask` (#163).
const askMock = vi.fn();
vi.mock("@tauri-apps/plugin-dialog", () => ({
  ask: (...args: unknown[]) => askMock(...args),
}));

import RunDetail from "./RunDetail";

const ATTEMPT_FIXED = {
  step_id: "code",
  attempt: 1,
  outcome: "fixed",
  summary: "committed the change",
  branch: "iacp/autofix-596-a1b2c3",
  raw_output: "OUTCOME: fixed\nBRANCH: iacp/autofix-596-a1b2c3",
  cost_usd: 0.01,
  ts: "2026-09-06T12:00:00",
};
const ATTEMPT_REJECTED = {
  step_id: "validate",
  attempt: 1,
  outcome: "rejected",
  summary: "no diff on branch",
  branch: null,
  raw_output: "OUTCOME: rejected\nREASON: empty branch",
  cost_usd: 0.0,
  ts: "2026-09-06T12:05:00",
};

function renderDetail(runId = "a1b2c3d4") {
  return render(
    <MemoryRouter initialEntries={[`/runs/${runId}`]}>
      <Routes>
        <Route path="/runs/:runId" element={<RunDetail />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("RunDetail page", () => {
  beforeEach(() => {
    listStepResultsMock.mockReset();
    listRunsMock.mockReset();
    cancelRunMock.mockReset();
    askMock.mockReset();
    // Default: run not in the recent-50 window — no status pill,
    // no cancel button. Individual tests override as needed.
    listRunsMock.mockResolvedValue([]);
  });

  afterEach(() => {
    cleanup();
    // The H5 poll-persistence test uses fake timers; restore real
    // timers so subsequent tests aren't affected.
    vi.useRealTimers();
  });

  it("renders the attempt list with outcomes", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED, ATTEMPT_REJECTED]);
    renderDetail();
    await waitFor(() => {
      expect(screen.getAllByTestId("attempt-row")).toHaveLength(2);
    });
    // Scope text assertions to the attempt list now that #152 adds
    // a Step rollup above it which also renders step_id text.
    const list = screen.getByTestId("attempt-list");
    expect(within(list).getByText("code")).toBeInTheDocument();
    expect(within(list).getByText("validate")).toBeInTheDocument();
    expect(within(list).getByText("fixed")).toBeInTheDocument();
    expect(within(list).getByText("rejected")).toBeInTheDocument();
    expect(within(list).getByText("committed the change")).toBeInTheDocument();
    // raw output hidden by default
    expect(screen.queryByTestId("raw-output")).not.toBeInTheDocument();
  });

  it("expands and collapses raw output per attempt", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED]);
    renderDetail();
    const user = userEvent.setup();
    await waitFor(() => screen.getByTestId("toggle-raw"));
    await user.click(screen.getByTestId("toggle-raw"));
    expect(screen.getByTestId("raw-output")).toHaveTextContent(
      "OUTCOME: fixed",
    );
    await user.click(screen.getByTestId("toggle-raw"));
    expect(screen.queryByTestId("raw-output")).not.toBeInTheDocument();
  });

  it("shows step rollup with attempt count, latest outcome, total cost (#152)", async () => {
    listStepResultsMock.mockResolvedValue([
      ATTEMPT_FIXED, // code, attempt 1, ok, 0.012
      ATTEMPT_REJECTED, // validate, attempt 1, failure, 0.005
    ]);
    renderDetail();
    await waitFor(() => {
      expect(screen.getByTestId("run-rollup")).toBeInTheDocument();
    });
    const rollup = screen.getByTestId("run-rollup");
    const rows = within(rollup).getAllByTestId("rollup-row");
    expect(rows).toHaveLength(2);
    // 'code' was retried 1× with ok outcome.
    const codeRow = rows.find((r) => r.dataset.stepId === "code")!;
    expect(within(codeRow).getByText("1× attempt")).toBeInTheDocument();
    expect(within(codeRow).getByTestId("rollup-outcome")).toHaveTextContent("fixed");
    // Cost rolled up across both attempts (0.01 + 0.0 = 0.01).
    const totalCost = within(rollup).getAllByTestId("rollup-cost");
    const sum = totalCost.reduce((acc, el) => acc + Number(el.textContent!.replace("$", "")), 0);
    expect(sum).toBeCloseTo(0.01, 3);
  });

  it("filters attempt list by summary / branch / raw_output (#152)", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED, ATTEMPT_REJECTED]);
    renderDetail();
    await waitFor(() => {
      expect(screen.getAllByTestId("attempt-row")).toHaveLength(2);
    });
    const input = screen.getByTestId("attempt-filter") as HTMLInputElement;
    await userEvent.type(input, "rejected");
    // Only ATTEMPT_REJECTED matches.
    await waitFor(() => {
      expect(screen.getAllByTestId("attempt-row")).toHaveLength(1);
    });
    expect(screen.getByTestId("attempt-count")).toHaveTextContent("1/2");
    await userEvent.click(screen.getByTestId("attempt-filter-clear"));
    expect(screen.getByTestId("attempt-count")).toHaveTextContent("2/2");
  });

  it("shows 'no matches' when filter excludes everything (#152)", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED]);
    renderDetail();
    await waitFor(() => {
      expect(screen.getByTestId("attempt-row")).toBeInTheDocument();
    });
    const input = screen.getByTestId("attempt-filter") as HTMLInputElement;
    await userEvent.type(input, "this-string-matches-nothing");
    expect(screen.getByTestId("attempt-filter-empty")).toBeInTheDocument();
    expect(screen.getByTestId("attempt-count")).toHaveTextContent("0/1");
  });

  it("shows the empty state for runs without step results", async () => {
    listStepResultsMock.mockResolvedValue([]);
    renderDetail();
    await waitFor(() => screen.getByTestId("detail-empty"));
    expect(screen.getByTestId("detail-empty")).toHaveTextContent(
      "No step attempts recorded",
    );
  });

  it("surfaces loader errors", async () => {
    listStepResultsMock.mockRejectedValue(new Error("db locked"));
    renderDetail();
    await waitFor(() => screen.getByTestId("detail-error"));
    expect(screen.getByTestId("detail-error")).toHaveTextContent(
      "db locked",
    );
  });

  it("shows the cancel button for running runs and flags on click", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED]);
    listRunsMock.mockResolvedValue([
      {
        run_id: "a1b2c3d4",
        project: "example/project",
        ticket_id: 42,
        status: "running",
        cost_usd: 0.01,
        started_at: "2026-09-09T12:00:00Z",
        ended_at: null,
        plan_name: "p",
        branch: null,
        pr_url: null,
        error: null,
      },
    ]);
    cancelRunMock.mockResolvedValue(true);
    askMock.mockResolvedValue(true);
    renderDetail();
    const button = await screen.findByTestId("detail-cancel-run");
    const user = userEvent.setup();
    await user.click(button);
    await waitFor(() => {
      expect(cancelRunMock).toHaveBeenCalledWith("a1b2c3d4");
    });
    // After flagging, the header shows the pending indicator.
    await screen.findByTestId("detail-cancel-pending");
  });

  it("does not cancel when the operator declines the dialog (#163)", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED]);
    listRunsMock.mockResolvedValue([
      {
        run_id: "a1b2c3d4",
        project: "example/project",
        ticket_id: 42,
        status: "running",
        cost_usd: 0.01,
        started_at: "2026-09-09T12:00:00Z",
        ended_at: null,
        plan_name: "p",
        branch: null,
        pr_url: null,
        error: null,
      },
    ]);
    askMock.mockResolvedValue(false);
    renderDetail();
    const button = await screen.findByTestId("detail-cancel-run");
    const user = userEvent.setup();
    await user.click(button);
    // Wait for the dialog to be invoked, then assert cancel was not.
    await waitFor(() => {
      expect(askMock).toHaveBeenCalled();
    });
    expect(cancelRunMock).not.toHaveBeenCalled();
  });

  it("hides the cancel button for terminal runs", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED]);
    listRunsMock.mockResolvedValue([
      {
        run_id: "a1b2c3d4",
        project: "example/project",
        ticket_id: 42,
        status: "completed",
        cost_usd: 0.01,
        started_at: "2026-09-09T12:00:00Z",
        ended_at: "2026-09-09T12:10:00Z",
        plan_name: "p",
        branch: null,
        pr_url: null,
        error: null,
      },
    ]);
    renderDetail();
    await waitFor(() => screen.getByTestId("attempt-list"));
    expect(screen.queryByTestId("detail-cancel-run")).not.toBeInTheDocument();
    expect(screen.getByTestId("status-pill")).toHaveTextContent("completed");
  });

  // H5 (#169): status pill must persist when the run ages out of
  // listRuns(50). The fix persists the last non-null run in a ref and
  // only overwrites state when a fresh fetch finds the run.
  //
  // Two scenarios:
  //   (a) Initial mount with [] listRuns → no pill is rendered
  //       (we never fabricate a run out of thin air).
  //   (b) Run is seen, then ages out during a poll → pill must stay.
  it("renders no status pill when listRuns returns [] on initial mount (#169)", async () => {
    listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED]);
    listRunsMock.mockResolvedValue([]); // run not in recent-50 window
    renderDetail();
    await waitFor(() => screen.getByTestId("attempt-list"));
    expect(screen.queryByTestId("status-pill")).not.toBeInTheDocument();
  });

  it("keeps the status pill when the run ages out during a poll (#169)", async () => {
    // The run is in the recent-50 window on initial mount but ages out
    // on a subsequent 3s poll. The pill must remain visible because the
    // operator is mid-page and we don't want it to vanish.
    vi.useFakeTimers();
    try {
      listStepResultsMock.mockResolvedValue([ATTEMPT_FIXED]);
      // Initial fetch returns the run; subsequent polls return [].
      listRunsMock
        .mockResolvedValueOnce([
          {
            run_id: "a1b2c3d4",
            project: "example/project",
            ticket_id: 42,
            status: "running", // still active → polling timer runs
            cost_usd: 0.01,
            started_at: "2026-09-09T12:00:00Z",
            ended_at: null,
            plan_name: "p",
            branch: null,
            pr_url: null,
            error: null,
          },
        ])
        .mockResolvedValue([]);
      renderDetail();
      // Flush the initial fetch microtasks so setRun(run) lands.
      await vi.advanceTimersByTimeAsync(0);
      expect(screen.getByTestId("status-pill")).toHaveTextContent("running");
      // Fire the 3s polling tick — listRuns resolves to []. Advance
      // microtasks so the .then((runs) => { if (found) ... }) branch
      // runs against the empty array (no state change expected).
      await vi.advanceTimersByTimeAsync(3000);
      await vi.advanceTimersByTimeAsync(0);
      // Pill must still be present with the previous status. Without
      // the H5 ref + "if (found)" guard, the polling callback's
      // `setRun(undefined)` / `setRun(null)` would have wiped the
      // state on this empty poll, removing the pill.
      expect(screen.getByTestId("status-pill")).toHaveTextContent("running");
    } finally {
      vi.useRealTimers();
    }
  });

  // H6 (#169): latest-outcome detection must work regardless of
  // insertion order. Previously `if (a.attempt >= prior.attemptCount)`
  // compared to the just-incremented count, which conflated "the
  // running count" with "the latest attempt index we've seen".
  it("rollup surfaces the latest outcome even when attempts arrive out of order (#169)", async () => {
    // Three attempts of "code", but the rows arrive in order 1, 3, 2.
    // (Real-world cause: the runner appends attempt 3's row between
    // attempts 1 and 2 when retry interleaving kicks in.)
    const a1 = {
      step_id: "code",
      attempt: 1,
      outcome: "failure",
      summary: "first try failed",
      branch: null,
      raw_output: "OUTCOME: failure",
      cost_usd: 0.01,
      ts: "2026-09-09T12:00:00",
    };
    const a3 = {
      step_id: "code",
      attempt: 3,
      outcome: "ok",
      summary: "third try fixed it",
      branch: null,
      raw_output: "OUTCOME: ok",
      cost_usd: 0.02,
      ts: "2026-09-09T12:02:00",
    };
    const a2 = {
      step_id: "code",
      attempt: 2,
      outcome: "failure",
      summary: "second try failed",
      branch: null,
      raw_output: "OUTCOME: failure",
      cost_usd: 0.015,
      ts: "2026-09-09T12:01:00",
    };
    listStepResultsMock.mockResolvedValue([a1, a3, a2]);
    renderDetail();
    await waitFor(() => screen.getByTestId("run-rollup"));
    const rows = within(screen.getByTestId("run-rollup")).getAllByTestId(
      "rollup-row",
    );
    expect(rows).toHaveLength(1);
    const codeRow = rows[0];
    expect(codeRow.dataset.stepId).toBe("code");
    // 3 attempts total.
    expect(within(codeRow).getByText("3× attempts")).toBeInTheDocument();
    // Latest is attempt 3 → "ok" outcome.
    expect(within(codeRow).getByTestId("rollup-outcome")).toHaveTextContent(
      "ok",
    );
    // Cost summed across all 3 (0.01 + 0.02 + 0.015 = 0.045).
    const cost = within(codeRow).getByTestId("rollup-cost");
    expect(Number(cost.textContent!.replace("$", ""))).toBeCloseTo(0.045, 3);
  });
});
