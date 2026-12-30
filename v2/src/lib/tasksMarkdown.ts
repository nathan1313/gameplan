/**
 * tasksMarkdown — parse and emit openspec tasks files
 * (`tasks.md`).
 *
 * Schema:
 *   ## <group heading>
 *   - [ ] X.Y description
 *   - [x] X.Y description
 *
 * Top-level checkboxes without a group heading land in an implicit
 * group with an empty header. Group headings are kept verbatim in
 * emit (the wizard doesn't currently edit them, but the schema
 * preserves them on round-trip).
 */

export interface TaskEntry {
  /** Full line text after the checkbox, e.g. "1.1 do the thing". */
  raw: string;
  /** Parsed checkbox state. */
  done: boolean;
  /** Best-effort numeric ID for keying React lists. Not stable across edits. */
  id: string;
}

export interface TasksSection {
  /** Raw heading text without the leading "## ", or "" for the implicit top group. */
  heading: string;
  tasks: TaskEntry[];
}

export interface ParsedTasks {
  sections: TasksSection[];
}

const HEADING_RE = /^## (.+?)\s*$/;
const CHECKBOX_RE = /^- \[( |x|X)\] (.+)$/;

export function parseTasks(text: string): ParsedTasks {
  const allLines = text.endsWith("\n") ? text.slice(0, -1).split("\n") : text.split("\n");
  const sections: TasksSection[] = [];
  let current: TasksSection = { heading: "", tasks: [] };

  let n = 0;
  for (const line of allLines) {
    const h = HEADING_RE.exec(line);
    if (h) {
      // Flush previous.
      if (current.heading !== "" || current.tasks.length > 0) {
        sections.push(current);
      }
      current = { heading: h[1], tasks: [] };
      continue;
    }
    const c = CHECKBOX_RE.exec(line);
    if (c) {
      const done = c[1] !== " ";
      current.tasks.push({
        raw: c[2],
        done,
        id: `t${n++}`,
      });
    }
  }
  if (current.heading !== "" || current.tasks.length > 0) {
    sections.push(current);
  }
  return { sections };
}

export function emitTasks(parsed: ParsedTasks): string {
  const parts: string[] = [];
  for (const s of parsed.sections) {
    if (s.heading) {
      parts.push(`## ${s.heading}`);
      parts.push("");
    }
    for (const t of s.tasks) {
      parts.push(`- [${t.done ? "x" : " "}] ${t.raw}`);
    }
  }
  while (parts.length > 0 && parts[parts.length - 1] === "") {
    parts.pop();
  }
  return parts.join("\n") + "\n";
}
