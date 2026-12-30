/**
 * /issues route unit tests.
 *
 * The /issues page consumes a stub listOpenIssues and renders one
 * IssueRow per issue. Each row links to the guided openspec planning
 * session for that issue (the old direct "Run" action was replaced
 * with plan-first).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import '@testing-library/jest-dom/vitest';

const listOpenIssuesMock = vi.fn();
const batchPlanStartMock = vi.fn();
const batchRunStartMock = vi.fn();
const issuePlannedMock = vi.fn();
const listPlansMock = vi.fn();

vi.mock("../lib/issuesLoader", () => ({
  listOpenIssues: (...args: unknown[]) => listOpenIssuesMock(...args),
  spawnRun: vi.fn(),
}));

vi.mock("../lib/batchLoader", () => ({
  batchPlanStart: (...args: unknown[]) => batchPlanStartMock(...args),
  batchRunStart: (...args: unknown[]) => batchRunStartMock(...args),
  issuePlanned: (...args: unknown[]) => issuePlannedMock(...args),
  batchPlanStatus: vi.fn().mockResolvedValue({ running: false, issues: [] }),
  batchRunStatus: vi.fn().mockResolvedValue({ running: false, plan: "", issues: [] }),
  BATCH_PLAN_EVENT: "batch-plan://progress",
  BATCH_PLAN_DONE_EVENT: "batch-plan://done",
  BATCH_RUN_EVENT: "batch-run://progress",
  BATCH_RUN_DONE_EVENT: "batch-run://done",
}));

// Tauri event bus stub: capture listeners so tests can fire batch
// progress events manually.
type EventCallback = (e: { payload: unknown }) => void;
const eventListeners = new Map<string, EventCallback[]>();
vi.mock("@tauri-apps/api/event", () => ({
  listen: async (name: string, cb: EventCallback) => {
    const list = eventListeners.get(name) ?? [];
    list.push(cb);
    eventListeners.set(name, list);
    return () => {
      eventListeners.set(
        name,
        (eventListeners.get(name) ?? []).filter((f) => f !== cb),
      );
    };
  },
}));

function fireEvent(name: string, payload: unknown) {
  for (const cb of eventListeners.get(name) ?? []) cb({ payload });
}

vi.mock("../lib/planLoader", () => ({
  listPlans: (...args: unknown[]) => listPlansMock(...args),
  loadPlan: vi.fn(),
  savePlan: vi.fn(),
}));

import Issues from "./Issues";

const STUB_ISSUE = {
  number: 122,
  title: "Title field rejects commas",
  repo: "example/project",
  labels: ["bug", "ios"],
  age: "3d",
};

const TWO_REPOS = [
  STUB_ISSUE,
  { number: 123, title: "Second project bug", repo: "example/project", labels: [], age: "1d" },
  { number: 7, title: "Gameplan bug", repo: "nathan1313/gameplan", labels: ["v2"], age: "2d" },
];

function renderIssues() {
  return render(
    <MemoryRouter initialEntries={["/issues"]}>
      <Issues />
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("/issues page", () => {
  beforeEach(() => {
    listOpenIssuesMock.mockReset();
    batchPlanStartMock.mockReset().mockResolvedValue(undefined);
    batchRunStartMock.mockReset().mockResolvedValue(undefined);
    issuePlannedMock.mockReset().mockResolvedValue(false);
    listPlansMock.mockReset().mockResolvedValue(["example-default"]);
    eventListeners.clear();
  });

  it("renders the empty state when no issues are returned", async () => {
    listOpenIssuesMock.mockResolvedValue([]);
    renderIssues();
    await waitFor(() => {
      expect(screen.getByTestId("issues-empty")).toBeInTheDocument();
    });
  });

  it("renders one row per issue with all required fields", async () => {
    listOpenIssuesMock.mockResolvedValue([STUB_ISSUE]);
    renderIssues();
    await waitFor(() => {
      const rows = screen.getAllByTestId("issue-row");
      expect(rows).toHaveLength(1);
    });
    const title = screen.getByTestId("issue-title");
    expect(title.textContent).toBe("Title field rejects commas");
  });

  it("renders a Plan link per row pointing at the planner for that issue", async () => {
    listOpenIssuesMock.mockResolvedValue([STUB_ISSUE]);
    renderIssues();
    await waitFor(() => {
      expect(screen.getByTestId("plan-button")).toBeInTheDocument();
    });
    const link = screen.getByTestId("plan-button");
    expect(link.getAttribute("href")).toBe(
      "/issues/plan?repo=example%2Fproject&number=122",
    );
  });

  it("groups issues by repo with a header per project", async () => {
    listOpenIssuesMock.mockResolvedValue(TWO_REPOS);
    renderIssues();
    await waitFor(() => {
      expect(screen.getAllByTestId("issue-group-header")).toHaveLength(2);
    });
    const repos = screen
      .getAllByTestId("issue-group-header")
      .map((h) => h.getAttribute("data-repo"));
    expect(repos).toEqual(["example/project", "nathan1313/gameplan"]);
    expect(screen.getAllByTestId("issue-row")).toHaveLength(3);
  });

  it("collapse toggle hides and restores a group's rows", async () => {
    listOpenIssuesMock.mockResolvedValue(TWO_REPOS);
    const user = userEvent.setup();
    renderIssues();
    await waitFor(() => {
      expect(screen.getAllByTestId("issue-row")).toHaveLength(3);
    });
    const aacHeader = screen
      .getAllByTestId("issue-group-header")
      .find((h) => h.getAttribute("data-repo") === "example/project")!;
    await user.click(
      within(aacHeader).getByTestId("group-collapse-toggle"),
    );
    // Only the gameplan row remains visible.
    await waitFor(() => {
      expect(screen.getAllByTestId("issue-row")).toHaveLength(1);
    });
    await user.click(
      within(aacHeader).getByTestId("group-collapse-toggle"),
    );
    await waitFor(() => {
      expect(screen.getAllByTestId("issue-row")).toHaveLength(3);
    });
  });

  it("group select-all checks exactly that group's issues", async () => {
    listOpenIssuesMock.mockResolvedValue(TWO_REPOS);
    const user = userEvent.setup();
    renderIssues();
    await waitFor(() => {
      expect(screen.getAllByTestId("issue-row")).toHaveLength(3);
    });
    const aacHeader = screen
      .getAllByTestId("issue-group-header")
      .find((h) => h.getAttribute("data-repo") === "example/project")!;
    await user.click(within(aacHeader).getByTestId("group-select-all"));
    const boxes = screen.getAllByTestId("issue-checkbox");
    // example/project has two issues, gameplan one — order follows the groups.
    expect(boxes.map((b) => (b as HTMLInputElement).checked)).toEqual([
      true, true, false,
    ]);
    expect(screen.getByTestId("issues-selected-count")).toHaveTextContent(
      "2 selected",
    );
    // Clicking again deselects the group.
    await user.click(within(aacHeader).getByTestId("group-select-all"));
    expect(
      screen.getAllByTestId("issue-checkbox").map(
        (b) => (b as HTMLInputElement).checked,
      ),
    ).toEqual([false, false, false]);
  });

  it("per-row checkbox updates the selected count", async () => {
    listOpenIssuesMock.mockResolvedValue(TWO_REPOS);
    const user = userEvent.setup();
    renderIssues();
    await waitFor(() => {
      expect(screen.getAllByTestId("issue-row")).toHaveLength(3);
    });
    const boxes = screen.getAllByTestId("issue-checkbox");
    await user.click(boxes[2]); // the gameplan issue
    expect(screen.getByTestId("issues-selected-count")).toHaveTextContent(
      "1 selected",
    );
    // The gameplan group header's select-all is now fully checked.
    const gpHeader = screen
      .getAllByTestId("issue-group-header")
      .find((h) => h.getAttribute("data-repo") === "nathan1313/gameplan")!;
    expect(
      (within(gpHeader).getByTestId("group-select-all") as HTMLInputElement)
        .checked,
    ).toBe(true);
  });

  it("Plan selected starts batch planning and the panel streams progress", async () => {
    listOpenIssuesMock.mockResolvedValue(TWO_REPOS);
    const user = userEvent.setup();
    renderIssues();
    await waitFor(() => {
      expect(screen.getAllByTestId("issue-row")).toHaveLength(3);
    });
    const aacHeader = screen
      .getAllByTestId("issue-group-header")
      .find((h) => h.getAttribute("data-repo") === "example/project")!;
    await user.click(within(aacHeader).getByTestId("group-select-all"));
    await user.click(screen.getByTestId("batch-plan-button"));
    expect(batchPlanStartMock).toHaveBeenCalledWith([
      { repo: "example/project", number: 122 },
      { repo: "example/project", number: 123 },
    ]);
    // Progress snapshot renders per-issue rows.
    fireEvent("batch-plan://progress", {
      running: true,
      issues: [
        { repo: "example/project", number: 122, stage: "planning", message: "turn 1", change_name: "issue-122" },
        { repo: "example/project", number: 123, stage: "queued", message: "", change_name: "issue-123" },
      ],
    });
    await waitFor(() => {
      expect(screen.getAllByTestId("batch-plan-row")).toHaveLength(2);
    });
    expect(screen.getAllByTestId("batch-plan-stage")[0]).toHaveTextContent(
      "planning",
    );
  });

  it("Run selected is disabled until every selected issue is planned", async () => {
    listOpenIssuesMock.mockResolvedValue([STUB_ISSUE]);
    issuePlannedMock.mockResolvedValue(false);
    const user = userEvent.setup();
    renderIssues();
    await waitFor(() => {
      expect(screen.getByTestId("issue-checkbox")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("issue-checkbox"));
    await waitFor(() => {
      expect(screen.getByTestId("batch-run-button")).toBeDisabled();
    });
    expect(batchRunStartMock).not.toHaveBeenCalled();
  });

  it("Run selected spawns batch runs with the chosen plan when planned", async () => {
    listOpenIssuesMock.mockResolvedValue([STUB_ISSUE]);
    issuePlannedMock.mockResolvedValue(true);
    const user = userEvent.setup();
    renderIssues();
    await waitFor(() => {
      expect(screen.getByTestId("issue-checkbox")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("issue-checkbox"));
    await waitFor(() => {
      expect(screen.getByTestId("batch-run-button")).toBeEnabled();
    });
    await user.click(screen.getByTestId("batch-run-button"));
    expect(batchRunStartMock).toHaveBeenCalledWith(
      [{ repo: "example/project", number: 122, phase: 0 }],
      "example-default",
    );
  });
});
