/**
 * hiveTranscript parser tests + RunDetail hive rendering.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "@testing-library/jest-dom/vitest";

import { parseHiveTranscript } from "../lib/hiveTranscript";

const SAMPLE_RAW = `FINAL ANSWER TEXT

--- hive transcript ---
## Round 1 — implementer (worker-a)

worker A first pass

## Manager (round 1 decision)

DELEGATE: worker-b
TASK: verify edge cases

## Round 2 — skeptic (worker-b)

worker B findings

## Manager (round 2 decision)

FINAL: synthesized`;

describe("parseHiveTranscript", () => {
  it("returns null when no marker exists", () => {
    expect(parseHiveTranscript("plain raw output")).toBeNull();
  });

  it("splits final output from the appendix", () => {
    const parsed = parseHiveTranscript(SAMPLE_RAW);
    expect(parsed).not.toBeNull();
    expect(parsed!.finalOutput).toBe("FINAL ANSWER TEXT");
  });

  it("parses sections in order with kinds", () => {
    const parsed = parseHiveTranscript(SAMPLE_RAW)!;
    expect(parsed.sections).toHaveLength(4);
    expect(parsed.sections[0]).toEqual({
      label: "Round 1 — implementer (worker-a)",
      body: "worker A first pass",
      kind: "worker",
    });
    expect(parsed.sections[1].kind).toBe("manager");
    expect(parsed.sections[1].body).toContain("DELEGATE: worker-b");
    expect(parsed.sections[2].label).toBe("Round 2 — skeptic (worker-b)");
    expect(parsed.sections[3].body).toContain("FINAL: synthesized");
  });
});

// ---- RunDetail rendering ----

const listStepResultsMock = vi.fn();
const listRunsMock = vi.fn();
const spawnRunMock = vi.fn();
vi.mock("../lib/stepResultsLoader", () => ({
  listStepResults: (...args: unknown[]) => listStepResultsMock(...args),
}));
vi.mock("../lib/runsLoader", () => ({
  listRuns: (...args: unknown[]) => listRunsMock(...args),
  cancelRun: vi.fn(),
}));
vi.mock("../lib/issuesLoader", () => ({
  spawnRun: (...args: unknown[]) => spawnRunMock(...args),
}));

import RunDetail from "./RunDetail";

const HIVE_ATTEMPT = {
  step_id: "do_attempt_fix",
  attempt: 1,
  outcome: "fixed",
  summary: "hive summary",
  branch: "fix/122",
  raw_output: SAMPLE_RAW,
  cost_usd: 0.42,
  ts: "2026-09-10T00:00:00Z",
};

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={["/runs/run-1"]}>
      <Routes>
        <Route path="/runs/:runId" element={<RunDetail />} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("RunDetail hive transcript", () => {
  it("renders the hive badge and the thread instead of a wall of text", async () => {
    listStepResultsMock.mockResolvedValue([HIVE_ATTEMPT]);
    listRunsMock.mockResolvedValue([]);
    const user = userEvent.setup();
    renderDetail();
    await waitFor(() => {
      expect(screen.getByTestId("hive-badge")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("toggle-raw"));
    await waitFor(() => {
      expect(screen.getByTestId("hive-transcript")).toBeInTheDocument();
    });
    // Manager + worker sections render in their lanes.
    expect(screen.getAllByTestId("hive-section-worker")).toHaveLength(2);
    expect(screen.getAllByTestId("hive-section-manager")).toHaveLength(2);
    expect(screen.getByTestId("hive-final").textContent).toContain(
      "FINAL ANSWER TEXT",
    );
    // The plain <pre> path is NOT used for hive output.
    expect(screen.queryByTestId("raw-output")).not.toBeInTheDocument();
  });

  it("plain attempts keep the <pre> raw view", async () => {
    listStepResultsMock.mockResolvedValue([
      { ...HIVE_ATTEMPT, raw_output: "just a normal answer" },
    ]);
    listRunsMock.mockResolvedValue([]);
    const user = userEvent.setup();
    renderDetail();
    await waitFor(() => {
      expect(screen.getByTestId("toggle-raw")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("hive-badge")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("toggle-raw"));
    expect(screen.getByTestId("raw-output")).toBeInTheDocument();
  });

  it("Re-run spawns the same plan + ticket and navigates to the new run", async () => {
    listStepResultsMock.mockResolvedValue([]);
    listRunsMock.mockResolvedValue([
      {
        run_id: "run-1",
        project: "example/project",
        ticket_id: 122,
        status: "failed",
        cost_usd: 0.3,
        started_at: "",
        ended_at: "2026-09-10T01:00:00Z",
        plan_name: "example-default",
        branch: null,
        pr_url: null,
      },
    ]);
    spawnRunMock.mockResolvedValue("run-2");
    const user = userEvent.setup();
    renderDetail();
    await waitFor(() => {
      expect(screen.getByTestId("detail-rerun")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("detail-rerun"));
    await waitFor(() => {
      expect(spawnRunMock).toHaveBeenCalledWith("example/project", 122, "example-default");
    });
    // The new run's detail loads (its id shows in the header).
    await waitFor(() => {
      expect(screen.getByTestId("run-id").textContent).toBe("run-2");
    });
  });

  it("polls attempts while the run is active", async () => {
    vi.useFakeTimers();
    try {
      listStepResultsMock.mockResolvedValue([]);
      listRunsMock.mockResolvedValue([
        {
          run_id: "run-1",
          project: "example/project",
          ticket_id: 122,
          status: "running",
          cost_usd: 0,
          started_at: "",
          ended_at: null,
          plan_name: null,
          branch: null,
          pr_url: null,
        },
      ]);
      renderDetail();
      await vi.advanceTimersByTimeAsync(0); // flush the initial fetch
      const baseline = listStepResultsMock.mock.calls.length;
      await vi.advanceTimersByTimeAsync(3000);
      expect(listStepResultsMock.mock.calls.length).toBeGreaterThan(baseline);
    } finally {
      vi.useRealTimers();
    }
  });
});
