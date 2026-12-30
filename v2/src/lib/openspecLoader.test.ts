/**
 * openspecLoader.test.ts — loadDashboard fetches all four sources in
 * parallel, surfaces the first failure with the offending stage, and
 * returns a typed payload when all succeed.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

const listChangesMock = vi.fn();
const listSpecsMock = vi.fn();
const currentVersionMock = vi.fn();
const latestVersionMock = vi.fn();
vi.mock("./openspec", () => ({
  listChanges: (...args: unknown[]) => listChangesMock(...args),
  listSpecs: (...args: unknown[]) => listSpecsMock(...args),
  currentVersion: () => currentVersionMock(),
  latestVersion: () => latestVersionMock(),
}));

import { loadDashboard } from "./openspecLoader";

const FAKE_CHANGES = { changes: [], root: { path: "/r", source: "nearest" } };
const FAKE_SPECS = { specs: [], root: { path: "/r", source: "nearest" } };

beforeEach(() => {
  listChangesMock.mockReset();
  listSpecsMock.mockReset();
  currentVersionMock.mockReset();
  latestVersionMock.mockReset();
});

describe("loadDashboard", () => {
  it("returns typed payload when all four calls succeed", async () => {
    listChangesMock.mockResolvedValue(FAKE_CHANGES);
    listSpecsMock.mockResolvedValue(FAKE_SPECS);
    currentVersionMock.mockResolvedValue("1.12.0");
    latestVersionMock.mockResolvedValue("1.12.0");
    const data = await loadDashboard("/r");
    expect(data.changes).toBe(FAKE_CHANGES);
    expect(data.specs).toBe(FAKE_SPECS);
    expect(data.currentVersion).toBe("1.12.0");
    expect(data.latestVersion).toBe("1.12.0");
  });

  it("forwards root to list calls", async () => {
    listChangesMock.mockResolvedValue(FAKE_CHANGES);
    listSpecsMock.mockResolvedValue(FAKE_SPECS);
    currentVersionMock.mockResolvedValue("1.12.0");
    latestVersionMock.mockResolvedValue("1.12.0");
    await loadDashboard("/my/repo");
    expect(listChangesMock).toHaveBeenCalledWith("/my/repo");
    expect(listSpecsMock).toHaveBeenCalledWith("/my/repo");
  });

  it("surfaces the first failure with the offending stage", async () => {
    listChangesMock.mockResolvedValue(FAKE_CHANGES);
    listSpecsMock.mockRejectedValue(new Error("no specs dir"));
    currentVersionMock.mockResolvedValue("1.12.0");
    latestVersionMock.mockResolvedValue("1.12.0");
    await expect(loadDashboard()).rejects.toMatchObject({
      message: "no specs dir",
      stage: "listSpecs",
    });
  });

  it("surfaces currentVersion failure", async () => {
    listChangesMock.mockResolvedValue(FAKE_CHANGES);
    listSpecsMock.mockResolvedValue(FAKE_SPECS);
    currentVersionMock.mockRejectedValue(new Error("no package.json"));
    latestVersionMock.mockResolvedValue("1.12.0");
    await expect(loadDashboard()).rejects.toMatchObject({ stage: "currentVersion" });
  });

  it("issues all four calls in parallel (no await between them)", async () => {
    // If serial, total time = sum of the four awaits (slow).
    // If parallel, total time ≈ max of the four awaits. We give each
    // call 50ms of artificial latency; serial would be ~200ms,
    // parallel ~50ms.
    const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
    listChangesMock.mockImplementation(async () => {
      await sleep(50);
      return FAKE_CHANGES;
    });
    listSpecsMock.mockImplementation(async () => {
      await sleep(50);
      return FAKE_SPECS;
    });
    currentVersionMock.mockImplementation(async () => {
      await sleep(50);
      return "1.12.0";
    });
    latestVersionMock.mockImplementation(async () => {
      await sleep(50);
      return "1.12.0";
    });
    const start = Date.now();
    await loadDashboard();
    const elapsed = Date.now() - start;
    // Serial would be 4*50 = 200ms; parallel ≈ 50ms. Allow 150ms
    // ceiling — anything in between is ambiguous, but anything
    // under 150ms is reliably parallel.
    expect(elapsed).toBeLessThan(150);
  });
});
