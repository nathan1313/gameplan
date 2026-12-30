import { describe, expect, it } from "vitest";
import { emitTasks, parseTasks } from "./tasksMarkdown";

const FIXTURE = `## 1. Foo

- [ ] 1.1 first
- [x] 1.2 second

## 2. Bar

- [ ] 2.1 do the thing
`;

describe("parseTasks", () => {
  it("parses two sections", () => {
    const p = parseTasks(FIXTURE);
    expect(p.sections).toHaveLength(2);
    expect(p.sections[0].heading).toBe("1. Foo");
    expect(p.sections[0].tasks.map((t) => [t.raw, t.done])).toEqual([
      ["1.1 first", false],
      ["1.2 second", true],
    ]);
    expect(p.sections[1].heading).toBe("2. Bar");
    expect(p.sections[1].tasks).toHaveLength(1);
  });

  it("returns empty for empty input", () => {
    expect(parseTasks("")).toEqual({ sections: [] });
  });

  it("treats leading tasks without a heading as the implicit group", () => {
    const p = parseTasks("- [ ] orphan\n- [x] done\n");
    expect(p.sections).toHaveLength(1);
    expect(p.sections[0].heading).toBe("");
    expect(p.sections[0].tasks).toHaveLength(2);
  });
});

describe("emitTasks", () => {
  it("round-trips FIXTURE", () => {
    const a = parseTasks(FIXTURE);
    const out = emitTasks(a);
    const b = parseTasks(out);
    expect(b).toEqual(a);
  });

  it("emits ## heading + blank line + tasks", () => {
    const out = emitTasks({
      sections: [
        {
          heading: "1. Setup",
          tasks: [{ id: "t0", raw: "1.1 step one", done: false }],
        },
      ],
    });
    expect(out).toBe("## 1. Setup\n\n- [ ] 1.1 step one\n");
  });

  it("emits checked task", () => {
    const out = emitTasks({
      sections: [{ heading: "", tasks: [{ id: "t0", raw: "1.1 x", done: true }] }],
    });
    expect(out).toBe("- [x] 1.1 x\n");
  });
});
