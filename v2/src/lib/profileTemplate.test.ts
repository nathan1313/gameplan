import { describe, expect, it } from "vitest";
import {
  parseIssueRef,
  renderTemplate,
  validateProfile,
} from "./profileTemplate";

describe("renderTemplate", () => {
  it("substitutes known state variables", () => {
    const out = renderTemplate(
      "REPO: {{state.repo}}\nISSUE: {{state.issue_number}}\nTITLE: {{state.issue.title}}",
      { repo: "example/project", number: 596, title: "Test title", body: "" },
    );
    expect(out).toContain("REPO: example/project");
    expect(out).toContain("ISSUE: 596");
    expect(out).toContain("TITLE: Test title");
  });

  it("leaves unknown variables empty", () => {
    const out = renderTemplate("{{state.repo}} - {{state.issue_number}}", {
      repo: "x/y",
    });
    expect(out).toBe("x/y - ");
  });

  it("tolerates whitespace inside the braces", () => {
    expect(renderTemplate("{{ state.repo }}", { repo: "a/b" })).toBe("a/b");
  });
});

describe("validateProfile", () => {
  const valid = {
    name: "x",
    model_provider: "openrouter",
    model_id: "deepseek/...",
    base_url: "https://openrouter.ai/api/v1",
    budget_usd: 0.5,
    system_prompt: "you are an iOS engineer",
    prompt_template: "ISSUE: {{state.issue_number}}",
  };

  it("returns no errors for a complete profile", () => {
    expect(validateProfile(valid)).toEqual([]);
  });

  it("flags empty required fields", () => {
    const errors = validateProfile({ ...valid, model_id: "" });
    expect(errors.some((e) => e.field === "model_id")).toBe(true);
  });

  it("flags bad base_url", () => {
    expect(validateProfile({ ...valid, base_url: "not-a-url" })).toEqual(
      expect.arrayContaining([expect.objectContaining({ field: "base_url" })]),
    );
  });

  it("allows empty base_url (treated as 'use provider default')", () => {
    expect(validateProfile({ ...valid, base_url: "" })).toEqual([]);
  });

  it("rejects negative budget", () => {
    expect(validateProfile({ ...valid, budget_usd: -0.01 })).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ field: "budget_usd" }),
      ]),
    );
  });
});

describe("parseIssueRef", () => {
  it("parses owner/repo#123", () => {
    expect(parseIssueRef("example/project#596")).toEqual({
      repo: "example/project",
      number: 596,
      title: "",
      body: "",
    });
  });

  it("rejects malformed", () => {
    expect(parseIssueRef("example/project")).toBeNull();
    expect(parseIssueRef("project#596")).toBeNull();
    expect(parseIssueRef("project")).toBeNull();
  });
});
