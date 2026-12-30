/**
 * batchOrder tests — the phase:N / priority:* conventions.
 */

import { describe, expect, it } from "vitest";

import { parsePhase, parsePriority, sortForBatch } from "../lib/batchOrder";

describe("parsePhase", () => {
  it("parses phase:N", () => {
    expect(parsePhase(["bug", "phase:2"])).toBe(2);
  });
  it("unlabeled is 0 (unphased)", () => {
    expect(parsePhase(["bug"])).toBe(0);
    expect(parsePhase([])).toBe(0);
  });
  it("ignores lookalikes", () => {
    expect(parsePhase(["phase:two", "phase-1", "epic"])).toBe(0);
  });
});

describe("parsePriority", () => {
  it("ranks high < medium < low < unlabeled", () => {
    expect(parsePriority(["priority:high"])).toBe(0);
    expect(parsePriority(["priority:medium"])).toBe(1);
    expect(parsePriority(["priority:low"])).toBe(2);
    expect(parsePriority(["bug"])).toBe(3);
  });
});

describe("sortForBatch", () => {
  it("sorts phase then priority, stable within a bucket", () => {
    const issues = [
      { id: "a", labels: ["phase:2"] },
      { id: "b", labels: ["priority:low"] },
      { id: "c", labels: ["phase:1", "priority:high"] },
      { id: "d", labels: ["priority:high"] },
      { id: "e", labels: ["phase:1", "priority:low"] },
      { id: "f", labels: ["phase:1", "priority:high"] },
    ];
    const order = sortForBatch(issues).map((i) => i.id);
    // phase 0: d (high), b (low); phase 1: c, f (high, stable), e
    // (low); phase 2: a.
    expect(order).toEqual(["d", "b", "c", "f", "e", "a"]);
  });

  it("does not mutate the input", () => {
    const issues = [
      { id: "a", labels: ["phase:2"] },
      { id: "b", labels: [] },
    ];
    sortForBatch(issues);
    expect(issues.map((i) => i.id)).toEqual(["a", "b"]);
  });
});
