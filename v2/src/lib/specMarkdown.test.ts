/**
 * specMarkdown.test.ts — round-trip fidelity is the contract. If
 * parse -> emit -> parse produces the same structure, the wizard
 * can edit freely without losing operator content.
 */

import { describe, expect, it } from "vitest";
import {
  emitSpecMarkdown,
  parseSpecMarkdown,
  type ParsedSpec,
} from "./specMarkdown";

const FIXTURE_A = `## ADDED Requirements

### Requirement: foo
Foo body line one.
Foo body line two.

#### Scenario: bar
- **WHEN** something happens
- **THEN** expected outcome
`;

const FIXTURE_B = `## ADDED Requirements

### Requirement: foo

#### Scenario: empty body
- **WHEN** 1
- **THEN** 2

### Requirement: no-scenario
Just a body, no scenarios.

## MODIFIED Requirements

### Requirement: bar
Modified body.

#### Scenario: only-then
- **WHEN** 1
- **THEN** 2

## REMOVED Requirements

### Requirement: baz
`;

describe("parseSpecMarkdown", () => {
  it("parses one section, one requirement, one scenario", () => {
    const p = parseSpecMarkdown(FIXTURE_A);
    expect(p.sections).toHaveLength(1);
    expect(p.sections[0].kind).toBe("ADDED");
    expect(p.sections[0].requirements).toHaveLength(1);
    const r = p.sections[0].requirements[0];
    expect(r.name).toBe("foo");
    expect(r.body).toBe("Foo body line one.\nFoo body line two.");
    expect(r.scenarios).toEqual([
      { name: "bar", when: "something happens", then: "expected outcome" },
    ]);
  });

  it("parses multiple sections and requirements", () => {
    const p = parseSpecMarkdown(FIXTURE_B);
    expect(p.sections.map((s) => s.kind)).toEqual([
      "ADDED",
      "MODIFIED",
      "REMOVED",
    ]);
    expect(p.sections[0].requirements.map((r) => r.name)).toEqual([
      "foo",
      "no-scenario",
    ]);
    expect(p.sections[0].requirements[0].scenarios).toHaveLength(1);
    expect(p.sections[0].requirements[1].scenarios).toHaveLength(0);
    expect(p.sections[1].requirements[0].name).toBe("bar");
    expect(p.sections[2].requirements[0].name).toBe("baz");
  });

  it("returns empty for empty input", () => {
    expect(parseSpecMarkdown("")).toEqual({ preamble: "", sections: [] });
  });

  it("drops empty sections on emit", () => {
    const parsed: ParsedSpec = {
      preamble: "",
      sections: [
        { kind: "ADDED", requirements: [] },
        {
          kind: "MODIFIED",
          requirements: [
            {
              name: "only",
              body: "x",
              scenarios: [],
            },
          ],
        },
      ],
    };
    const out = emitSpecMarkdown(parsed);
    // The empty ADDED section is dropped, MODIFIED survives.
    expect(out).toContain("## MODIFIED Requirements");
    expect(out).not.toContain("## ADDED Requirements");
  });
});

describe("emitSpecMarkdown", () => {
  it("round-trips FIXTURE_A: parse -> emit -> parse gives the same structure", () => {
    const a = parseSpecMarkdown(FIXTURE_A);
    const emitted = emitSpecMarkdown(a);
    const b = parseSpecMarkdown(emitted);
    expect(b).toEqual(a);
  });

  it("round-trips FIXTURE_B", () => {
    const a = parseSpecMarkdown(FIXTURE_B);
    const emitted = emitSpecMarkdown(a);
    const b = parseSpecMarkdown(emitted);
    expect(b).toEqual(a);
  });

  it("emits canonical headings", () => {
    const out = emitSpecMarkdown({
      preamble: "",
      sections: [
        {
          kind: "ADDED",
          requirements: [
            {
              name: "r",
              body: "b",
              scenarios: [{ name: "s", when: "w", then: "t" }],
            },
          ],
        },
      ],
    });
    expect(out).toMatch(/^## ADDED Requirements\n/);
    expect(out).toMatch(/\n### Requirement: r\n/);
    expect(out).toMatch(/\n#### Scenario: s\n/);
    expect(out).toMatch(/- \*\*WHEN\*\* w\n/);
    expect(out).toMatch(/- \*\*THEN\*\* t\n/);
  });

  it("trims trailing blank lines", () => {
    const out = emitSpecMarkdown({
      preamble: "",
      sections: [
        {
          kind: "ADDED",
          requirements: [{ name: "r", body: "b", scenarios: [] }],
        },
      ],
    });
    expect(out).not.toMatch(/\n\n\n/);
  });

  it("preserves preamble on round-trip", () => {
    const withPreamble = `## Purpose

This capability does something important.

## ADDED Requirements

### Requirement: foo
Body.

#### Scenario: s
- **WHEN** w
- **THEN** t
`;
    const a = parseSpecMarkdown(withPreamble);
    expect(a.preamble).toContain("## Purpose");
    expect(a.preamble).toContain("This capability does something important.");
    const emitted = emitSpecMarkdown(a);
    expect(emitted).toContain("## Purpose");
    expect(emitted).toContain("## ADDED Requirements");
    const b = parseSpecMarkdown(emitted);
    expect(b).toEqual(a);
  });
});
