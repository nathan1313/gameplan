/**
 * openspec.test.ts — shape-checks the typed wrappers. All `invoke`
 * calls are mocked; these tests don't reach the Rust side at all.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

const invokeMock = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}));

import {
  archive,
  currentVersion,
  getStatus,
  latestVersion,
  listChanges,
  listSpecs,
  newChange,
  readArtifact,
  validate,
  validateAll,
  writeArtifact,
  type ChangeListResponse,
  type ChangeStatus,
  type SpecListResponse,
} from "./openspec";

const FAKE_CHANGE_LIST: ChangeListResponse = {
  changes: [
    {
      name: "v3-embedded-openspec-lib",
      completedTasks: 0,
      totalTasks: 12,
      lastModified: "2026-09-08T13:00:00.000Z",
      status: "in-progress",
    },
  ],
  root: { path: "/home/user/projects/gameplan/v2", source: "nearest" },
};

const FAKE_SPEC_LIST: SpecListResponse = {
  specs: [
    { id: "tauri-app-nav", requirementCount: 3 },
    { id: "tauri-profile-commands", requirementCount: 4 },
  ],
  root: { path: "/home/user/projects/gameplan/v2", source: "nearest" },
};

const FAKE_STATUS: ChangeStatus = {
  changeName: "v3-embedded-openspec-lib",
  schemaName: "spec-driven",
  artifactPaths: {
    proposal: {
      outputPath: "proposal.md",
      resolvedOutputPath:
        "/home/user/projects/gameplan/v2/openspec/changes/v3-embedded-openspec-lib/proposal.md",
      existingOutputPaths: [
        "/home/user/projects/gameplan/v2/openspec/changes/v3-embedded-openspec-lib/proposal.md",
      ],
    },
  },
  nextSteps: ["Write proposal", "Write specs", "Write design", "Write tasks"],
  artifacts: [
    { id: "proposal", status: "done", outputPath: "proposal.md" },
    { id: "specs", status: "ready", outputPath: "specs/..." },
    { id: "design", status: "ready", outputPath: "design.md" },
    {
      id: "tasks",
      status: "blocked",
      missingDeps: ["specs", "design"],
      outputPath: "tasks.md",
    },
  ],
  applyRequires: ["tasks"],
  isPlanningComplete: false,
  isComplete: false,
};

beforeEach(() => {
  invokeMock.mockReset();
});

describe("openspec list", () => {
  it("listChanges forwards root to invoke and returns parsed payload", async () => {
    invokeMock.mockResolvedValueOnce(FAKE_CHANGE_LIST);
    const result = await listChanges("/repo");
    expect(result).toEqual(FAKE_CHANGE_LIST);
    expect(invokeMock).toHaveBeenCalledWith("openspec_list_changes", {
      root: "/repo",
    });
  });

  it("listChanges without root sends null", async () => {
    invokeMock.mockResolvedValueOnce(FAKE_CHANGE_LIST);
    await listChanges();
    expect(invokeMock).toHaveBeenCalledWith("openspec_list_changes", {
      root: null,
    });
  });

  it("listSpecs returns the catalog", async () => {
    invokeMock.mockResolvedValueOnce(FAKE_SPEC_LIST);
    const result = await listSpecs();
    expect(result.specs[0].id).toBe("tauri-app-nav");
  });
});

describe("openspec status", () => {
  it("forwards change and root", async () => {
    invokeMock.mockResolvedValueOnce(FAKE_STATUS);
    const s = await getStatus("v3-embedded-openspec-lib", "/repo");
    expect(s.artifacts.find((a) => a.id === "tasks")?.status).toBe("blocked");
    expect(invokeMock).toHaveBeenCalledWith("openspec_status", {
      change: "v3-embedded-openspec-lib",
      root: "/repo",
    });
  });
});

describe("openspec newChange", () => {
  it("sends description and goal when provided", async () => {
    invokeMock.mockResolvedValueOnce({ ok: true });
    await newChange({
      name: "feat-x",
      description: "what",
      goal: "why",
      root: "/repo",
    });
    expect(invokeMock).toHaveBeenCalledWith("openspec_new_change", {
      name: "feat-x",
      description: "what",
      goal: "why",
      root: "/repo",
    });
  });

  it("sends null for missing description and goal", async () => {
    invokeMock.mockResolvedValueOnce({ ok: true });
    await newChange({ name: "feat-x" });
    expect(invokeMock).toHaveBeenCalledWith("openspec_new_change", {
      name: "feat-x",
      description: null,
      goal: null,
      root: null,
    });
  });
});

describe("openspec artifact read/write", () => {
  it("readArtifact forwards change + artifactPath", async () => {
    invokeMock.mockResolvedValueOnce("# proposal\n\nHello");
    const text = await readArtifact("c", "proposal.md");
    expect(text).toContain("Hello");
    expect(invokeMock).toHaveBeenCalledWith("openspec_read_artifact", {
      change: "c",
      artifactPath: "proposal.md",
      root: null,
    });
  });

  it("writeArtifact forwards contents", async () => {
    invokeMock.mockResolvedValueOnce(undefined);
    await writeArtifact("c", "proposal.md", "body", "/repo");
    expect(invokeMock).toHaveBeenCalledWith("openspec_write_artifact", {
      change: "c",
      artifactPath: "proposal.md",
      contents: "body",
      root: "/repo",
    });
  });
});

describe("openspec validate / archive", () => {
  it("validate forwards", async () => {
    invokeMock.mockResolvedValueOnce({ valid: true });
    await validate("c", "/repo");
    expect(invokeMock).toHaveBeenCalledWith("openspec_validate", {
      change: "c",
      root: "/repo",
    });
  });

  it("validateAll sends no change", async () => {
    invokeMock.mockResolvedValueOnce({ items: [] });
    await validateAll();
    expect(invokeMock).toHaveBeenCalledWith("openspec_validate_all", {
      root: null,
    });
  });

  it("archive forwards", async () => {
    invokeMock.mockResolvedValueOnce({ archivedAs: "..." });
    await archive("c");
    expect(invokeMock).toHaveBeenCalledWith("openspec_archive", {
      change: "c",
      root: null,
    });
  });
});

describe("openspec version", () => {
  it("currentVersion returns a semver string", async () => {
    invokeMock.mockResolvedValueOnce("1.12.0");
    const v = await currentVersion();
    expect(v).toBe("1.12.0");
    expect(invokeMock).toHaveBeenCalledWith("openspec_current_version");
  });

  it("latestVersion returns a semver string", async () => {
    invokeMock.mockResolvedValueOnce("1.12.0");
    const v = await latestVersion();
    expect(v).toBe("1.12.0");
  });
});
