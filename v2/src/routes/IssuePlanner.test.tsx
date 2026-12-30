/**
 * IssuePlanner tests — seeding, change-name default, artifact block
 * extraction, and the write-to-change flow. ModelPicker is stubbed;
 * planningChat + openspec wrappers are mocked at the module boundary.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import "@testing-library/jest-dom/vitest";

const fetchIssueGhMock = vi.fn();
vi.mock("../lib/profilesLoader", () => ({
  fetchIssueGh: (...args: unknown[]) => fetchIssueGhMock(...args),
}));

const planningChatMock = vi.fn();
const ensureRepoCheckoutMock = vi.fn();
vi.mock("../lib/planningChat", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/planningChat")>();
  return {
    ...actual,
    planningChat: (...args: unknown[]) => planningChatMock(...args),
    ensureRepoCheckout: (...args: unknown[]) => ensureRepoCheckoutMock(...args),
  };
});

const newChangeMock = vi.fn();
const writeArtifactMock = vi.fn();
const validateChangeMock = vi.fn();
vi.mock("../lib/openspec", () => ({
  newChange: (...args: unknown[]) => newChangeMock(...args),
  writeArtifact: (...args: unknown[]) => writeArtifactMock(...args),
  validate: (...args: unknown[]) => validateChangeMock(...args),
  getStatus: vi.fn(),
}));

const appendTurnMock = vi.fn();
const loadSessionMock = vi.fn();
vi.mock("../lib/planningSession", () => ({
  appendTurn: (...args: unknown[]) => appendTurnMock(...args),
  loadSession: (...args: unknown[]) => loadSessionMock(...args),
}));

const spawnRunMock = vi.fn();
const dryRunMock = vi.fn();
vi.mock("../lib/issuesLoader", () => ({
  spawnRun: (...args: unknown[]) => spawnRunMock(...args),
  dryRun: (...args: unknown[]) => dryRunMock(...args),
}));

const listPlansMock = vi.fn();
const loadPlanMock = vi.fn();
const savePlanMergedMock = vi.fn();
vi.mock("../lib/planLoader", () => ({
  listPlans: (...args: unknown[]) => listPlansMock(...args),
  loadPlan: (...args: unknown[]) => loadPlanMock(...args),
  savePlanMerged: (...args: unknown[]) => savePlanMergedMock(...args),
}));

vi.mock("../components/ModelPicker", () => ({
  ModelPicker: (props: {
    value: { model_provider: string; model_id: string; base_url: string };
    onChange: (v: { model_provider: string; model_id: string; base_url: string }) => void;
  }) => (
    <div>
      <span data-testid="picker-value">
        {props.value.model_provider}/{props.value.model_id}
      </span>
      <button
        type="button"
        data-testid="pick-model"
        onClick={() =>
          props.onChange({
            model_provider: "minimax",
            model_id: "MiniMax-M3",
            base_url: "",
          })
        }
      >
        pick model
      </button>
    </div>
  ),
}));

import IssuePlanner, { defaultChangeName, kickoffMessage } from "./IssuePlanner";
import { extractArtifactBlocks } from "../lib/planningChat";

const STUB_ISSUE = {
  number: 122,
  title: "Title field rejects commas",
  body: "Commas in the title silently truncate.",
};

function renderPlanner() {
  return render(
    <MemoryRouter initialEntries={["/issues/plan?repo=example/project&number=122"]}>
      <IssuePlanner />
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("defaultChangeName", () => {
  it("slugifies the title and prefixes the issue number", () => {
    expect(defaultChangeName("Title field rejects commas", 122)).toBe(
      "issue-122-title-field-rejects-commas",
    );
  });

  it("falls back to a bare number when the title has no slug chars", () => {
    expect(defaultChangeName("!!!", 7)).toBe("issue-7");
  });
});

describe("kickoffMessage", () => {
  it("contains the issue number, title, body, repo, and drive instructions", () => {
    const msg = kickoffMessage(STUB_ISSUE, "example/project");
    expect(msg).toContain("#122");
    expect(msg).toContain("Title field rejects commas");
    expect(msg).toContain("Commas in the title silently truncate.");
    expect(msg).toContain("example/project");
    expect(msg).toContain("Drive the openspec planning process");
    expect(msg).toContain("clarifying questions");
  });
});

describe("extractArtifactBlocks", () => {
  it("extracts tagged fenced blocks", () => {
    const text =
      "Here's the proposal:\n\n```openspec:proposal.md\n# Why\nFoo\n```\n\nAnd specs:\n\n```openspec:specs/foo/spec.md\n## Purpose\nBar\n```";
    expect(extractArtifactBlocks(text)).toEqual([
      { path: "proposal.md", contents: "# Why\nFoo" },
      { path: "specs/foo/spec.md", contents: "## Purpose\nBar" },
    ]);
  });

  it("skips traversal paths and plain fenced blocks", () => {
    const text =
      "```openspec:../evil.md\nnope\n```\n\n```yaml\nname: x\n```";
    expect(extractArtifactBlocks(text)).toEqual([]);
  });
});

describe("IssuePlanner", () => {
  beforeEach(() => {
    fetchIssueGhMock.mockResolvedValue(STUB_ISSUE);
    ensureRepoCheckoutMock.mockResolvedValue("/home/user/projects/project");
    listPlansMock.mockResolvedValue(["example-default", "example-quick"]);
    spawnRunMock.mockResolvedValue("run-abc123");
    // Default: planningSession has no prior history → the kickoff runs.
    // Individual tests can override with `loadSessionMock.mockResolvedValue([...])`.
    loadSessionMock.mockResolvedValue([]);
    appendTurnMock.mockResolvedValue({
      role: "user",
      text: "",
      ts: new Date().toISOString(),
      model: null,
      changeName: null,
    });
    // Default: the auto-start kickoff resolves with a benign answer.
    planningChatMock.mockResolvedValue({
      answer: "What is the scope?",
      session_id: "sess-auto",
    });
  });

  it("loads the issue and defaults the change name", async () => {
    renderPlanner();
    await waitFor(() => {
      expect(screen.getByTestId("planner-issue-title").textContent).toContain(
        "#122 Title field rejects commas",
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId("planner-change-name")).toHaveValue(
        "issue-122-title-field-rejects-commas",
      );
    });
    expect(fetchIssueGhMock).toHaveBeenCalledWith("example/project", 122);
  });

  it("defaults the model to MiniMax-M3 and auto-sends the kickoff once", async () => {
    renderPlanner();
    await waitFor(() => {
      expect(planningChatMock).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByTestId("picker-value").textContent).toBe(
      "minimax/MiniMax-M3",
    );
    const call = planningChatMock.mock.calls[0][0] as {
      provider: string;
      modelId: string;
      message: string;
      sessionId?: string;
      cwd?: string;
    };
    expect(call.provider).toBe("minimax");
    expect(call.modelId).toBe("MiniMax-M3");
    expect(call.sessionId).toBeUndefined();
    // The kickoff waits for the checkout and scopes the chat to it.
    expect(call.cwd).toBe("/home/user/projects/project");
    expect(call.message).toContain("#122: Title field rejects commas");
    expect(call.message).toContain("Commas in the title silently truncate.");
    expect(ensureRepoCheckoutMock).toHaveBeenCalledWith("example/project");
    expect(screen.getByTestId("planner-repo-root").textContent).toContain(
      "/home/user/projects/project",
    );
  });

  it("threads the session id from the kickoff into operator turns", async () => {
    const user = userEvent.setup();
    renderPlanner();
    // Auto-start completes with sess-auto.
    await waitFor(() => {
      expect(screen.getByTestId("planner-thinking")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getAllByTestId("planner-assistant")).toHaveLength(1);
    });
    await user.click(screen.getByTestId("planner-input"));
    await user.paste("scope is title only");
    await user.click(screen.getByTestId("planner-send"));
    await waitFor(() => {
      expect(planningChatMock).toHaveBeenCalledTimes(2);
    });
    expect(planningChatMock).toHaveBeenNthCalledWith(2, {
      provider: "minimax",
      modelId: "MiniMax-M3",
      message: "scope is title only",
      sessionId: "sess-auto",
      cwd: "/home/user/projects/project",
    });
  });

  it("writes an artifact block into the change (creating it on first write)", async () => {
    planningChatMock
      .mockResolvedValueOnce({ answer: "What is the scope?", session_id: "sess-1" })
      .mockResolvedValueOnce({
        answer:
          "Proposal:\n\n```openspec:proposal.md\n# Why\nDo the thing.\n```",
        session_id: "sess-1",
      });
    newChangeMock.mockResolvedValueOnce({
      change_name: "issue-122-title-field-rejects-commas",
      status: "created",
    });
    writeArtifactMock.mockResolvedValueOnce({
      change_name: "issue-122-title-field-rejects-commas",
      artifact_path: "proposal.md",
      status: "written",
    });
    const user = userEvent.setup();
    renderPlanner();
    // Wait for the auto-start to finish before sending our turn.
    await waitFor(() => {
      expect(screen.getAllByTestId("planner-assistant")).toHaveLength(1);
    });
    await user.click(screen.getByTestId("planner-input"));
    await user.paste("title only, draft the proposal");
    await user.click(screen.getByTestId("planner-send"));
    await waitFor(() => {
      expect(screen.getByTestId("block-write")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("block-write"));
    await waitFor(() => {
      expect(screen.getByTestId("block-written")).toBeInTheDocument();
    });
    expect(newChangeMock).toHaveBeenCalledWith({
      name: "issue-122-title-field-rejects-commas",
      description: "Title field rejects commas",
      root: "/home/user/projects/project",
    });
    expect(writeArtifactMock).toHaveBeenCalledWith(
      "issue-122-title-field-rejects-commas",
      "proposal.md",
      "# Why\nDo the thing.",
      "/home/user/projects/project",
    );
    // Wizard link appears after the change exists.
    expect(screen.getByTestId("planner-open-wizard")).toBeInTheDocument();
  });

  it("preselects the plan matching the issue's repo", async () => {
    listPlansMock.mockResolvedValue(["zzz-other", "project-default"]);
    renderPlanner();
    await waitFor(() => {
      expect(screen.getByTestId("planner-plan-select")).toHaveValue("project-default");
    });
  });

  it("run section spawns a run for this issue and links to it", async () => {
    const user = userEvent.setup();
    renderPlanner();
    await waitFor(() => {
      expect(screen.getByTestId("planner-run-button")).toBeEnabled();
    });
    // Default pick is the first plan; switch to the second.
    await user.selectOptions(screen.getByTestId("planner-plan-select"), "example-quick");
    await user.click(screen.getByTestId("planner-run-button"));
    await waitFor(() => {
      expect(screen.getByTestId("planner-run-link")).toBeInTheDocument();
    });
    expect(spawnRunMock).toHaveBeenCalledWith("example/project", 122, "example-quick");
    expect(screen.getByTestId("planner-run-link").getAttribute("href")).toBe(
      "/runs/run-abc123",
    );
  });

  it("clone-plan creates a plan named for the issue and opens the editor", async () => {
    loadPlanMock.mockResolvedValue({
      name: "example-default",
      description: "base",
      steps: [{ id: "fetch", step: "fetch_issue", profiles: [] }],
    });
    savePlanMergedMock.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/issues/plan?repo=example/project&number=122"]}>
        <Routes>
          <Route path="/issues/plan" element={<IssuePlanner />} />
          <Route path="/editor/:name" element={<div data-testid="dest-editor" />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("planner-clone-plan")).toBeEnabled();
    });
    await user.click(screen.getByTestId("planner-clone-plan"));
    await waitFor(() => {
      expect(screen.getByTestId("dest-editor")).toBeInTheDocument();
    });
    expect(loadPlanMock).toHaveBeenCalledWith("example-default");
    expect(savePlanMergedMock).toHaveBeenCalledWith(
      "issue-122-title-field-rejects-commas",
      expect.objectContaining({
        name: "issue-122-title-field-rejects-commas",
        description: "Plan for example/project#122: Title field rejects commas",
      }),
    );
  });

  it("collapsible panel pins the issue body in the sidebar", async () => {
    const user = userEvent.setup();
    renderPlanner();
    await waitFor(() => {
      expect(screen.getByTestId("planner-issue-panel")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("planner-issue-body")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("planner-issue-toggle"));
    expect(screen.getByTestId("planner-issue-body").textContent).toContain(
      "Commas in the title silently truncate.",
    );
    await user.click(screen.getByTestId("planner-issue-toggle"));
    expect(screen.queryByTestId("planner-issue-body")).not.toBeInTheDocument();
  });

  it("inline validate reports success after the change exists", async () => {
    planningChatMock
      .mockResolvedValueOnce({ answer: "q?", session_id: "s" })
      .mockResolvedValueOnce({
        answer: "```openspec:proposal.md\n# Why\nX\n```",
        session_id: "s",
      });
    newChangeMock.mockResolvedValueOnce({ change_name: "c", status: "created" });
    writeArtifactMock.mockResolvedValueOnce({});
    validateChangeMock.mockResolvedValueOnce({ valid: true });
    const user = userEvent.setup();
    renderPlanner();
    await waitFor(() => {
      expect(screen.getAllByTestId("planner-assistant")).toHaveLength(1);
    });
    await user.click(screen.getByTestId("planner-input"));
    await user.paste("draft it");
    await user.click(screen.getByTestId("planner-send"));
    await waitFor(() => {
      expect(screen.getByTestId("block-write")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("block-write"));
    await waitFor(() => {
      expect(screen.getByTestId("planner-validate")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("planner-validate"));
    await waitFor(() => {
      expect(screen.getByTestId("planner-valid-ok")).toBeInTheDocument();
    });
    expect(validateChangeMock).toHaveBeenCalledWith(
      "issue-122-title-field-rejects-commas",
      "/home/user/projects/project",
    );
  });

  it("surfaces chat errors without losing the transcript", async () => {
    planningChatMock
      .mockResolvedValueOnce({ answer: "What is the scope?", session_id: "s" })
      .mockRejectedValueOnce(new Error("hermes boom"));
    const user = userEvent.setup();
    renderPlanner();
    await waitFor(() => {
      expect(screen.getAllByTestId("planner-assistant")).toHaveLength(1);
    });
    await user.click(screen.getByTestId("planner-input"));
    await user.paste("go");
    await user.click(screen.getByTestId("planner-send"));
    await waitFor(() => {
      expect(screen.getByTestId("planner-error").textContent).toContain(
        "hermes boom",
      );
    });
    // Kickoff + the operator's turn both remain visible.
    expect(screen.getAllByTestId("planner-user")).toHaveLength(2);
  });

  // #138: dry-run button mirrors `gameplan run --dry-run` from the CLI.
  it("renders a Dry-run button that surfaces the JSON output", async () => {
    const user = userEvent.setup();
    listPlansMock.mockResolvedValue(["example-quick"]);
    loadPlanMock.mockResolvedValue({
      name: "example-quick",
      steps: [{ id: "fetch", step: "fetch_issue", profiles: [] }],
    });
    fetchIssueGhMock.mockResolvedValue({
      number: 122,
      title: "Test",
      body: "body",
      labels: [],
    });
    dryRunMock.mockResolvedValue(
      JSON.stringify({ steps: [{ id: "fetch", prompt: "hi" }] }),
    );
    renderPlanner();
    await waitFor(() => {
      expect(screen.getByTestId("planner-dryrun-button")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("planner-dryrun-button"));
    await waitFor(() => {
      expect(screen.getByTestId("planner-dryrun-output")).toBeInTheDocument();
    });
    expect(dryRunMock).toHaveBeenCalledWith("example/project", 122, "example-quick");
    expect(screen.getByTestId("planner-dryrun-output").textContent).toContain(
      '"steps"',
    );
  });

  it("surfaces dry-run errors inline (no output panel)", async () => {
    const user = userEvent.setup();
    listPlansMock.mockResolvedValue(["example-quick"]);
    loadPlanMock.mockResolvedValue({
      name: "example-quick",
      steps: [{ id: "fetch", step: "fetch_issue", profiles: [] }],
    });
    fetchIssueGhMock.mockResolvedValue({
      number: 122,
      title: "Test",
      body: "body",
      labels: [],
    });
    dryRunMock.mockRejectedValue(new Error("dry-run blew up"));
    renderPlanner();
    await waitFor(() => {
      expect(screen.getByTestId("planner-dryrun-button")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("planner-dryrun-button"));
    await waitFor(() => {
      expect(screen.getByTestId("planner-dryrun-error")).toBeInTheDocument();
    });
    expect(screen.getByTestId("planner-dryrun-error")).toHaveTextContent(
      "dry-run blew up",
    );
  });

  // #170 / planning-resume: hydrates messages from the session log and
  // skips the kickoff when prior conversation exists.
  it("resumes an existing planning session: hydrates messages, skips kickoff", async () => {
    loadSessionMock.mockResolvedValue([
      { role: "user",      text: "fix the thing",  ts: "2026-09-21T11:00:00Z", model: null,                changeName: null },
      { role: "assistant", text: "I will fix it.", ts: "2026-09-21T11:00:05Z", model: "openai/gpt-4o-mini", changeName: null },
    ]);
    renderPlanner();
    // Wait for the chat list to render both resumed messages.
    await waitFor(() => {
      expect(screen.getByText("fix the thing")).toBeInTheDocument();
      expect(screen.getByText("I will fix it.")).toBeInTheDocument();
    });
    // The kickoff must NOT have been sent — the operator already had
    // this conversation. planningChat is our canary.
    expect(planningChatMock).not.toHaveBeenCalled();
  });

  // #170 / planning-resume: every send persists user+assistant turns
  // to the on-disk JSONL log via planningSession.appendTurn.
  it("persists user + assistant turns to the planning-session log", async () => {
    loadSessionMock.mockResolvedValue([]); // fresh start; kickoff runs
    planningChatMock.mockResolvedValue({
      answer: "I'll start with proposal.md.",
      session_id: "sess-1",
    });
    renderPlanner();
    // Wait for the kickoff's assistant message to appear.
    await waitFor(() => {
      expect(screen.getByText("I'll start with proposal.md."))
        .toBeInTheDocument();
    });
    // kickoff user + assistant = 2 appends; planningChat was called once.
    expect(appendTurnMock).toHaveBeenCalledTimes(2);
  });
});
