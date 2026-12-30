/**
 * planLoader unit tests.
 *
 * Pure TypeScript — no DOM, no Tauri runtime. We mock @tauri-apps/api/core's
 * invoke so we can drive each function with canned responses and assert
 * the roundtrip behavior without spinning up Tauri.
 */

import { describe, expect, it, vi, beforeEach } from "vitest";

// Mock @tauri-apps/api/core's invoke. Each test sets the mock implementation
// in beforeEach.
const invokeMock = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}));

// Import after the mock is registered.
const {
  loadPlan,
  savePlan,
  listPlans,
  listExamplePlans,
  importExamplePlan,
} = await import("./planLoader");
const { invoke } = await import("@tauri-apps/api/core");

describe("planLoader", () => {
  beforeEach(() => {
    invokeMock.mockReset();
  });

  describe("loadPlan", () => {
    it("calls invoke('read_plan') and parses the YAML", async () => {
      const yaml = [
        "name: example-default",
        "description: Default gameplan for project tickets",
        "steps:",
        "  - id: fetch",
        "    step: fetch_issue",
        "    profiles: []",
        "    max_attempts: 2",
      ].join("\n");
      invokeMock.mockResolvedValueOnce(yaml);

      const plan = await loadPlan("example-default");
      expect(plan.name).toBe("example-default");
      expect(plan.description).toBe("Default gameplan for project tickets");
      expect(plan.steps).toHaveLength(1);
      expect(plan.steps[0].id).toBe("fetch");
      expect(plan.steps[0].step).toBe("fetch_issue");
      expect(plan.steps[0].profiles).toEqual([]);
      expect(plan.steps[0].max_attempts).toBe(2);
      expect(invokeMock).toHaveBeenCalledWith("read_plan", { name: "example-default" });
    });

    it("throws on YAML parse error", async () => {
      invokeMock.mockResolvedValueOnce("name: example-default\nsteps: [\n  - oops");
      await expect(loadPlan("example-default")).rejects.toThrow();
    });

    it("throws when the underlying Tauri command fails", async () => {
      invokeMock.mockRejectedValueOnce(new Error("file not found: example-default"));
      await expect(loadPlan("example-default")).rejects.toThrow(/example-default/);
    });

    it("throws on empty name", async () => {
      await expect(loadPlan("")).rejects.toThrow(/name is required/);
    });
  });

  describe("savePlan", () => {
    it("serializes the plan to YAML and calls write_plan", async () => {
      const plan = {
        name: "foo",
        steps: [
          { id: "fetch", step: "fetch_issue", profiles: [] },
          {
            id: "code",
            step: "do_attempt_fix",
            profiles: ["example-coder"],
            timeout: 900,
          },
        ],
      };
      invokeMock.mockResolvedValueOnce(undefined);

      await savePlan("foo", plan);
      expect(invokeMock).toHaveBeenCalledTimes(1);
      const [cmd, args] = invokeMock.mock.calls[0];
      expect(cmd).toBe("write_plan");
      expect(args.name).toBe("foo");
      expect(args.contents).toContain("name: foo");
      expect(args.contents).toContain("do_attempt_fix");
      expect(args.contents).toContain("example-coder");
    });

    it("roundtrips: loadPlan(savePlan output) equals the original", async () => {
      const original = {
        name: "rt",
        steps: [
          { id: "fetch", step: "fetch_issue", profiles: [] },
          { id: "code", step: "do_attempt_fix", profiles: ["p1"] },
        ],
      };

      // First call: write_plan returns nothing.
      invokeMock.mockResolvedValueOnce(undefined);
      await savePlan("rt", original);

      // Capture the YAML that savePlan sent to invoke.
      const writtenYaml = invokeMock.mock.calls[0][1].contents as string;

      // Second call: read_plan returns that YAML.
      invokeMock.mockResolvedValueOnce(writtenYaml);
      const loaded = await loadPlan("rt");
      expect(loaded).toEqual(original);
    });

    it("throws on empty name", async () => {
      await expect(savePlan("", { name: "x", steps: [] })).rejects.toThrow(
        /name is required/,
      );
    });
  });

  describe("listPlans", () => {
    it("calls invoke('list_plans') and returns the array", async () => {
      invokeMock.mockResolvedValueOnce(["example-default", "example-default-createpr"]);
      const names = await listPlans();
      expect(names).toEqual(["example-default", "example-default-createpr"]);
      expect(invokeMock).toHaveBeenCalledWith("list_plans");
    });

    it("returns an empty array when the plans dir is empty", async () => {
      invokeMock.mockResolvedValueOnce([]);
      const names = await listPlans();
      expect(names).toEqual([]);
    });
  });

  describe("listExamplePlans", () => {
    it("calls invoke('list_example_plans') and returns the array", async () => {
      invokeMock.mockResolvedValueOnce([
        { name: "alpha", path: "/ex/alpha.yaml", summary: "alpha-summary" },
        { name: "beta", path: "/ex/beta.yaml", summary: "" },
      ]);
      const result = await listExamplePlans();
      expect(result).toHaveLength(2);
      expect(result[0].name).toBe("alpha");
      expect(result[0].summary).toBe("alpha-summary");
      expect(result[1].summary).toBe("");
      expect(invokeMock).toHaveBeenCalledWith("list_example_plans");
    });

    it("returns an empty array when the wheel data is missing", async () => {
      invokeMock.mockResolvedValueOnce([]);
      const result = await listExamplePlans();
      expect(result).toEqual([]);
    });
  });

  describe("importExamplePlan", () => {
    it("calls invoke('import_example_plan') with force=false by default", async () => {
      invokeMock.mockResolvedValueOnce("/home/.gameplan/plans/foo.yaml");
      const dst = await importExamplePlan("foo");
      expect(dst).toBe("/home/.gameplan/plans/foo.yaml");
      expect(invokeMock).toHaveBeenCalledWith("import_example_plan", {
        name: "foo",
        force: false,
      });
    });

    it("passes force=true when requested", async () => {
      invokeMock.mockResolvedValueOnce("/home/.gameplan/plans/foo.yaml");
      await importExamplePlan("foo", true);
      expect(invokeMock).toHaveBeenCalledWith("import_example_plan", {
        name: "foo",
        force: true,
      });
    });
  });
});