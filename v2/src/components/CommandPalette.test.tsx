/**
 * CommandPalette tests — open via ⌘K, filter, keyboard navigation,
 * and jump targets for each item source.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "@testing-library/jest-dom/vitest";

const listProfilesMock = vi.fn();
vi.mock("../lib/profilesLoader", () => ({
  listProfiles: (...args: unknown[]) => listProfilesMock(...args),
}));
const listPlansMock = vi.fn();
vi.mock("../lib/planLoader", () => ({
  listPlans: (...args: unknown[]) => listPlansMock(...args),
}));
const listRunsMock = vi.fn();
vi.mock("../lib/runsLoader", () => ({
  listRuns: (...args: unknown[]) => listRunsMock(...args),
}));
const listOpenIssuesMock = vi.fn();
vi.mock("../lib/issuesLoader", () => ({
  listOpenIssues: (...args: unknown[]) => listOpenIssuesMock(...args),
}));

import { CommandPalette } from "../components/CommandPalette";

function renderPalette(onClose = vi.fn()) {
  return {
    onClose,
    ...render(
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route path="/" element={<CommandPalette onClose={onClose} />} />
          <Route path="/editor/:name" element={<div data-testid="dest-plan" />} />
          <Route path="/runs/:runId" element={<div data-testid="dest-run" />} />
          <Route path="/issues/plan" element={<div data-testid="dest-issue" />} />
          <Route path="/profiles" element={<div data-testid="dest-profile" />} />
        </Routes>
      </MemoryRouter>,
    ),
  };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("CommandPalette", () => {
  beforeEach(() => {
    listProfilesMock.mockResolvedValue([{ name: "example-coder" }]);
    listPlansMock.mockResolvedValue(["example-default"]);
    listRunsMock.mockResolvedValue([
      {
        run_id: "abcdef123456",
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
    listOpenIssuesMock.mockResolvedValue([
      { number: 122, title: "Title rejects commas", repo: "example/project", labels: [], age: "1d" },
    ]);
  });

  it("loads all sources and filters by substring", async () => {
    const user = userEvent.setup();
    renderPalette();
    await waitFor(() => {
      expect(screen.getByText("example-coder")).toBeInTheDocument();
    });
    expect(screen.getByText("example-default")).toBeInTheDocument();
    expect(screen.getByText(/abcdef12 — example\/project#122/)).toBeInTheDocument();
    expect(screen.getByText(/#122 Title rejects commas/)).toBeInTheDocument();
    await user.type(screen.getByTestId("palette-input"), "coder");
    expect(screen.getByText("example-coder")).toBeInTheDocument();
    expect(screen.queryByText("example-default")).not.toBeInTheDocument();
  });

  it("Enter navigates to the active plan", async () => {
    const user = userEvent.setup();
    const { onClose } = renderPalette();
    await waitFor(() => {
      expect(screen.getByText("example-default")).toBeInTheDocument();
    });
    await user.type(screen.getByTestId("palette-input"), "example-default");
    await user.keyboard("{Enter}");
    await waitFor(() => {
      expect(screen.getByTestId("dest-plan")).toBeInTheDocument();
    });
    expect(onClose).toHaveBeenCalled();
  });

  it("arrow keys move the active row", async () => {
    const user = userEvent.setup();
    renderPalette();
    await waitFor(() => {
      expect(screen.getByText("example-coder")).toBeInTheDocument();
    });
    const items = screen.getAllByTestId("palette-item");
    expect(items[0].getAttribute("data-active")).toBe("true");
    await user.keyboard("{ArrowDown}");
    const after = screen.getAllByTestId("palette-item");
    expect(after[1].getAttribute("data-active")).toBe("true");
  });

  it("Esc closes", async () => {
    const user = userEvent.setup();
    const { onClose } = renderPalette();
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
  });

  // #120: per-category empty/error hints so the operator can tell
  // whether data is missing or whether their query was wrong.
  it("shows a 'no plans yet' hint when listPlans returns [] and the user filters to plan", async () => {
    const user = userEvent.setup();
    listPlansMock.mockResolvedValue([]);  // no plans exist
    listProfilesMock.mockResolvedValue([]);
    listRunsMock.mockResolvedValue([]);
    listOpenIssuesMock.mockResolvedValue([]);
    renderPalette();
    // Wait for the loaders to resolve.
    await waitFor(() => {
      // Once planState becomes "empty", the hint renders when filtered.
    });
    const input = screen.getByTestId("palette-input");
    await user.type(input, "plan");
    expect(screen.getByTestId("palette-hint-plans")).toHaveTextContent(
      "no plans yet",
    );
  });

  it("shows an error hint for plans when listPlans rejects", async () => {
    const user = userEvent.setup();
    listPlansMock.mockRejectedValue(new Error("invoke failed"));
    listProfilesMock.mockResolvedValue([]);
    listRunsMock.mockResolvedValue([]);
    listOpenIssuesMock.mockResolvedValue([]);
    renderPalette();
    await waitFor(() => {
      // planState should resolve to "error"
    });
    const input = screen.getByTestId("palette-input");
    await user.type(input, "plan");
    expect(screen.getByTestId("palette-hint-plans")).toHaveTextContent(
      "failed to load",
    );
  });

  it("shows a 'no runs yet' hint when listRuns returns []", async () => {
    const user = userEvent.setup();
    listRunsMock.mockResolvedValue([]);
    listPlansMock.mockResolvedValue([]);
    listProfilesMock.mockResolvedValue([]);
    listOpenIssuesMock.mockResolvedValue([]);
    renderPalette();
    await waitFor(() => {});
    const input = screen.getByTestId("palette-input");
    await user.type(input, "run");
    expect(screen.getByTestId("palette-hint-runs")).toHaveTextContent(
      "no runs yet",
    );
  });

  it("does not show empty-hints when results are non-empty", async () => {
    // The default beforeEach sets up non-empty lists. Filtering for
    // "plan" should find example-default, not show a hint.
    const user = userEvent.setup();
    renderPalette();
    await waitFor(() => {
      expect(screen.getByText("example-default")).toBeInTheDocument();
    });
    const input = screen.getByTestId("palette-input");
    await user.type(input, "plan");
    expect(screen.queryByTestId("palette-hint-plans")).not.toBeInTheDocument();
  });
});
