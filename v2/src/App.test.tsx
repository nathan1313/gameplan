/**
 * App-level navigation tests.
 *
 * The nav bar is the only way to move between the four surfaces
 * without typing URLs, so the load-bearing assertions are: all
 * four links render, clicking one swaps the visible surface, and
 * the active link is visually distinct.
 *
 * Route loaders are mocked — these tests exercise navigation, not
 * the surfaces' data plumbing (each surface has its own test file
 * for that).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const listRunsMock = vi.fn().mockResolvedValue([]);
vi.mock("./lib/runsLoader", () => ({
  listRuns: (...args: unknown[]) => listRunsMock(...args),
}));
vi.mock("./lib/issuesLoader", () => ({
  listOpenIssues: vi.fn().mockResolvedValue([]),
  spawnRun: vi.fn(),
}));
vi.mock("./lib/profilesLoader", () => ({
  listProfiles: vi.fn().mockResolvedValue([]),
  listProfileNames: vi.fn().mockResolvedValue([]),
  getProfile: vi.fn(),
  saveProfile: vi.fn(),
}));
const loadPlanMock = vi.fn();
vi.mock("./lib/planLoader", () => ({
  listPlans: vi.fn().mockResolvedValue(["example-default", "example-default-createpr"]),
  loadPlan: (...args: unknown[]) => loadPlanMock(...args),
  listStepTypes: vi.fn().mockResolvedValue(["fetch_issue", "do_attempt_fix"]),
  savePlan: vi.fn(),
}));
vi.mock("./lib/stepResultsLoader", () => ({
  listStepResults: vi.fn().mockResolvedValue([]),
}));
// PlanCanvas pulls in reactflow; the nav tests don't need the real
// canvas, and jsdom can't measure nodes for layout anyway.
vi.mock("./components/PlanCanvas", () => ({
  PlanCanvas: ({ plan }: { plan: { name: string } }) => (
    <div data-testid="plan-canvas-stub">{plan.name}</div>
  ),
}));

import App from "./App";

afterEach(cleanup);

const STUB_PLAN = {
  name: "example-default-createpr",
  steps: [{ id: "fetch", profiles: ["example-coder"] }],
};

function renderApp(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <App />
    </MemoryRouter>,
  );
}

describe("App nav", () => {
  beforeEach(() => {
    listRunsMock.mockResolvedValue([]);
  });

  it("shows a running-count badge on the Runs tab when runs are active", async () => {
    loadPlanMock.mockResolvedValue(STUB_PLAN);
    listRunsMock.mockResolvedValue([
      {
        run_id: "abc123",
        project: "example/project",
        ticket_id: 1,
        status: "running",
        cost_usd: 0,
        started_at: "",
        ended_at: null,
        plan_name: null,
        branch: null,
        pr_url: null,
      },
    ]);
    renderApp("/runs");
    await waitFor(() => {
      expect(screen.getByTestId("runs-badge")).toHaveTextContent("1");
    });
  });

  it("renders a nav link per surface", () => {
    loadPlanMock.mockResolvedValue(STUB_PLAN);
    renderApp("/runs");
    for (const id of ["nav-editor", "nav-profiles", "nav-runs", "nav-issues"]) {
      expect(screen.getByTestId(id)).toBeInTheDocument();
    }
  });

  it("clicking a nav link renders the target surface", async () => {
    loadPlanMock.mockResolvedValue(STUB_PLAN);
    const user = userEvent.setup();
    renderApp("/runs");
    await user.click(screen.getByTestId("nav-issues"));
    await waitFor(() =>
      expect(screen.getByTestId("issues-empty")).toBeInTheDocument(),
    );
    await user.click(screen.getByTestId("nav-runs"));
    await waitFor(() =>
      expect(screen.getByTestId("runs-empty")).toBeInTheDocument(),
    );
  });

  it("highlights the active route's nav link", async () => {
    loadPlanMock.mockResolvedValue(STUB_PLAN);
    renderApp("/runs");
    await waitFor(() =>
      expect(screen.getByTestId("nav-runs")).toHaveClass("bg-blue-600"),
    );
    expect(screen.getByTestId("nav-editor")).not.toHaveClass("bg-blue-600");
  });

  it("keeps Runs highlighted on the run detail route", async () => {
    loadPlanMock.mockResolvedValue(STUB_PLAN);
    renderApp("/runs/abc123");
    await waitFor(() =>
      expect(screen.getByTestId("nav-runs")).toHaveClass("bg-blue-600"),
    );
  });

  it("deep-links /editor/:name into the named plan", async () => {
    loadPlanMock.mockResolvedValue(STUB_PLAN);
    renderApp("/editor/example-default-createpr");
    await waitFor(() =>
      expect(loadPlanMock).toHaveBeenCalledWith("example-default-createpr"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("plan-canvas-stub")).toHaveTextContent(
        "example-default-createpr",
      ),
    );
  });

  // #139: `/` should NOT land on /editor (the most-broken route).
  // Redirect to /runs instead so operators opening the GUI see
  // something useful.
  it("redirects `/` to /runs (not /editor)", async () => {
    loadPlanMock.mockResolvedValue(STUB_PLAN);
    renderApp("/");
    // The Runs page's empty-state or cost-rollup should render, not
    // the Editor's plan-canvas-stub.
    await waitFor(() => {
      expect(screen.getByTestId("nav-runs")).toHaveClass("bg-blue-600");
    });
    expect(screen.queryByTestId("plan-canvas-stub")).not.toBeInTheDocument();
  });
});
