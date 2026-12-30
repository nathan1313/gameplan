/**
 * OpenSpecEditor.test.tsx — wizard coverage.
 *
 * - renders the change name and artifact sidebar
 * - blocked artifact button is disabled
 * - clicking a ready artifact switches the editor pane
 * - Validate button calls openspec_validate and shows success/failure
 * - Archive button disabled when not planningComplete; enabled otherwise
 * - Archive success navigates to /openspec
 * - missing change renders the "not found" link back to dashboard
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";

const getStatusMock = vi.fn();
const readArtifactMock = vi.fn();
const validateMock = vi.fn();
const archiveMock = vi.fn();
const writeArtifactMock = vi.fn();
vi.mock("../lib/openspec", () => ({
  getStatus: (...args: unknown[]) => getStatusMock(...args),
  readArtifact: (...args: unknown[]) => readArtifactMock(...args),
  validate: (...args: unknown[]) => validateMock(...args),
  archive: (...args: unknown[]) => archiveMock(...args),
  writeArtifact: (...args: unknown[]) => writeArtifactMock(...args),
}));

// Tauri's WKWebView swallows JS dialogs, so the archive confirmation
// is now routed through @tauri-apps/plugin-dialog's `ask` (#163).
const askMock = vi.fn();
vi.mock("@tauri-apps/plugin-dialog", () => ({
  ask: (...args: unknown[]) => askMock(...args),
}));

import OpenSpecEditor from "./OpenSpecEditor";

function renderEditor(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route
          path="/openspec/editor/:changeName"
          element={<OpenSpecEditor />}
        />
        <Route path="/openspec" element={<div data-testid="dashboard-stub">dashboard</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

const READY_STATUS = {
  changeName: "v3-foo",
  schemaName: "spec-driven",
  artifactPaths: {},
  nextSteps: [],
  artifacts: [
    { id: "proposal", status: "ready" },
    { id: "specs", status: "blocked", missingDeps: ["proposal"] },
    { id: "design", status: "blocked", missingDeps: ["proposal"] },
    { id: "tasks", status: "blocked", missingDeps: ["specs", "design"] },
  ],
  applyRequires: ["tasks"],
  isPlanningComplete: false,
  isComplete: false,
};

const PLANNING_COMPLETE_STATUS = {
  ...READY_STATUS,
  artifacts: [
    { id: "proposal", status: "done" },
    { id: "specs", status: "done" },
    { id: "design", status: "done" },
    { id: "tasks", status: "done" },
  ],
  isPlanningComplete: true,
  isComplete: true,
};

afterEach(cleanup);
beforeEach(() => {
  getStatusMock.mockReset();
  readArtifactMock.mockReset();
  validateMock.mockReset();
  archiveMock.mockReset();
  writeArtifactMock.mockReset();
  askMock.mockReset();
  askMock.mockResolvedValue(true);
  // readArtifact is called per artifact; default to empty bodies.
  readArtifactMock.mockResolvedValue("");
});

describe("OpenSpecEditor", () => {
  it("renders the change name and artifact sidebar", async () => {
    getStatusMock.mockResolvedValue(READY_STATUS);
    renderEditor("/openspec/editor/v3-foo");
    expect(await screen.findByTestId("wizard-change-name")).toHaveTextContent("v3-foo");
    const buttons = screen.getAllByTestId("artifact-button");
    expect(buttons).toHaveLength(4);
    expect(buttons[0]).toHaveAttribute("data-artifact-id", "proposal");
  });

  it("blocked artifacts are disabled in the sidebar", async () => {
    getStatusMock.mockResolvedValue(READY_STATUS);
    renderEditor("/openspec/editor/v3-foo");
    const buttons = await screen.findAllByTestId("artifact-button");
    // proposal:ready is enabled; the other three are blocked.
    expect((buttons[0] as HTMLButtonElement).disabled).toBe(false);
    expect((buttons[1] as HTMLButtonElement).disabled).toBe(true);
    expect((buttons[2] as HTMLButtonElement).disabled).toBe(true);
    expect((buttons[3] as HTMLButtonElement).disabled).toBe(true);
  });

  it("default active artifact is proposal and renders an ArtifactEditor textarea", async () => {
    getStatusMock.mockResolvedValue(READY_STATUS);
    renderEditor("/openspec/editor/v3-foo");
    const textarea = await screen.findByTestId("artifact-editor-body");
    expect(textarea).toBeInTheDocument();
  });

  it("Archive button is disabled when planning is incomplete", async () => {
    getStatusMock.mockResolvedValue(READY_STATUS);
    renderEditor("/openspec/editor/v3-foo");
    const archive = await screen.findByTestId("archive-button");
    expect(archive).toBeDisabled();
  });

  it("Archive button is enabled when planning is complete and navigates on success", async () => {
    getStatusMock.mockResolvedValue(PLANNING_COMPLETE_STATUS);
    archiveMock.mockResolvedValue({});
    const user = userEvent.setup();
    // The destructive archive call must be gated on the dialog plugin.
    renderEditor("/openspec/editor/v3-foo");
    const archive = await screen.findByTestId("archive-button");
    expect(archive).not.toBeDisabled();
    await user.click(archive);
    await waitFor(() =>
      expect(archiveMock).toHaveBeenCalledWith("v3-foo", undefined),
    );
    await waitFor(() =>
      expect(screen.getByTestId("dashboard-stub")).toBeInTheDocument(),
    );
  });

  it("does not archive when the operator declines the dialog (#163)", async () => {
    getStatusMock.mockResolvedValue(PLANNING_COMPLETE_STATUS);
    askMock.mockResolvedValueOnce(false);
    const user = userEvent.setup();
    renderEditor("/openspec/editor/v3-foo");
    const archive = await screen.findByTestId("archive-button");
    await user.click(archive);
    await waitFor(() => {
      expect(askMock).toHaveBeenCalled();
    });
    expect(archiveMock).not.toHaveBeenCalled();
    // Operator stays on the editor (no navigation).
    expect(screen.queryByTestId("dashboard-stub")).not.toBeInTheDocument();
  });

  it("gates the destructive archive call on the dialog result (#163)", async () => {
    getStatusMock.mockResolvedValue(PLANNING_COMPLETE_STATUS);
    archiveMock.mockResolvedValue({});
    const user = userEvent.setup();
    renderEditor("/openspec/editor/v3-foo");
    const archive = await screen.findByTestId("archive-button");
    // First click: confirm — archive runs, navigates away.
    await user.click(archive);
    await waitFor(() =>
      expect(archiveMock).toHaveBeenCalledTimes(1),
    );
  });

  it("Validate success renders the green All-checks-passed panel", async () => {
    getStatusMock.mockResolvedValue(READY_STATUS);
    validateMock.mockResolvedValue({ valid: true });
    const user = userEvent.setup();
    renderEditor("/openspec/editor/v3-foo");
    await screen.findByTestId("wizard-change-name");
    await user.click(screen.getByTestId("validate-button"));
    const ok = await screen.findByTestId("validate-ok");
    expect(ok).toHaveTextContent("All checks passed");
  });

  it("Validate failure renders each issue with its level and message", async () => {
    getStatusMock.mockResolvedValue(READY_STATUS);
    validateMock.mockResolvedValue({
      valid: false,
      issues: [
        { level: "ERROR", path: "proposal.md", message: "missing ## Why" },
        { level: "WARNING", path: "design.md", message: "missing Risks" },
      ],
    });
    const user = userEvent.setup();
    renderEditor("/openspec/editor/v3-foo");
    await screen.findByTestId("wizard-change-name");
    await user.click(screen.getByTestId("validate-button"));
    const issues = await screen.findAllByTestId("validate-issue");
    expect(issues).toHaveLength(2);
    expect(issues[0]).toHaveAttribute("data-level", "ERROR");
    expect(issues[0]).toHaveTextContent("missing ## Why");
  });

  it("missing change renders a link back to dashboard", async () => {
    getStatusMock.mockRejectedValue(new Error("change not found"));
    renderEditor("/openspec/editor/ghost");
    const link = await screen.findByTestId("wizard-missing");
    expect(link).toHaveTextContent("ghost");
  });
});
