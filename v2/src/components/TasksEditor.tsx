/**
 * TasksEditor — structured checkbox list editor for tasks.md.
 *
 * Parses the file, renders one row per task with a checkbox and an
 * editable label, plus an "Add task" button per section. Saving
 * writes the canonical markdown back through emitTasks().
 */

import { useEffect, useRef, useState } from "react";

import { writeArtifact } from "../lib/openspec";
import { relativeTime } from "../lib/relativeTime";
import { emitTasks, parseTasks, type ParsedTasks } from "../lib/tasksMarkdown";

interface TasksEditorProps {
  changeName: string;
  artifactPath: string;
  initialBody: string;
  root?: string;
}

type SaveStatus =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved"; at: number }
  | { kind: "error"; message: string };

const DEBOUNCE_MS = 500;

export function TasksEditor({
  changeName,
  artifactPath,
  initialBody,
  root,
}: TasksEditorProps) {
  const [parsed, setParsed] = useState<ParsedTasks>(() =>
    parseTasks(initialBody),
  );
  const [status, setStatus] = useState<SaveStatus>({ kind: "idle" });
  const dirtyRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  async function flushSave(current: ParsedTasks) {
    if (!dirtyRef.current) return;
    dirtyRef.current = false;
    setStatus({ kind: "saving" });
    try {
      await writeArtifact(changeName, artifactPath, emitTasks(current), root);
      setStatus({ kind: "saved", at: Date.now() });
    } catch (e) {
      setStatus({
        kind: "error",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }

  function schedule(next: ParsedTasks) {
    dirtyRef.current = true;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      flushSave(next);
    }, DEBOUNCE_MS);
  }

  function flushImmediate(next: ParsedTasks) {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    flushSave(next);
  }

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  function toggle(idxSection: number, idxTask: number) {
    const next: ParsedTasks = {
      sections: parsed.sections.map((s, si) =>
        si === idxSection
          ? {
              ...s,
              tasks: s.tasks.map((t, ti) =>
                ti === idxTask ? { ...t, done: !t.done } : t,
              ),
            }
          : s,
      ),
    };
    setParsed(next);
    schedule(next);
  }

  function editLabel(
    idxSection: number,
    idxTask: number,
    newRaw: string,
  ) {
    const next: ParsedTasks = {
      sections: parsed.sections.map((s, si) =>
        si === idxSection
          ? {
              ...s,
              tasks: s.tasks.map((t, ti) =>
                ti === idxTask ? { ...t, raw: newRaw } : t,
              ),
            }
          : s,
      ),
    };
    setParsed(next);
    schedule(next);
  }

  function addTask(idxSection: number) {
    const next: ParsedTasks = {
      sections: parsed.sections.map((s, si) =>
        si === idxSection
          ? { ...s, tasks: [...s.tasks, { id: `t${Date.now()}`, raw: "new task", done: false }] }
          : s,
      ),
    };
    setParsed(next);
    flushImmediate(next);
  }

  return (
    <div className="space-y-4" data-testid="tasks-editor">
      {parsed.sections.map((s, idxSection) => (
        <div key={idxSection} className="space-y-1" data-testid="tasks-section">
          <h3 className="text-sm font-semibold text-foreground">
            {s.heading || "(top-level)"}
          </h3>
          <ul className="space-y-1">
            {s.tasks.map((t, idxTask) => (
              <li key={t.id} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={t.done}
                  onChange={() => toggle(idxSection, idxTask)}
                  data-testid="tasks-checkbox"
                />
                <input
                  type="text"
                  className="flex-1 rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
                  value={t.raw}
                  onChange={(e) => editLabel(idxSection, idxTask, e.target.value)}
                  onBlur={() => flushImmediate(parsed)}
                  data-testid="tasks-label"
                />
              </li>
            ))}
          </ul>
          <button
            type="button"
            className="rounded border border-border bg-card px-2 py-0.5 text-xs text-foreground hover:bg-secondary"
            onClick={() => addTask(idxSection)}
            data-testid="tasks-add"
          >
            + Add task
          </button>
        </div>
      ))}
      <SaveStatusView status={status} />
    </div>
  );
}

function SaveStatusView({ status }: { status: SaveStatus }) {
  switch (status.kind) {
    case "idle":
      return (
        <p className="text-xs text-muted-foreground" data-testid="tasks-save-status">
          No changes yet
        </p>
      );
    case "saving":
      return (
        <p className="text-xs text-muted-foreground" data-testid="tasks-save-status">
          Saving...
        </p>
      );
    case "saved":
      return (
        <p className="text-xs text-green-400" data-testid="tasks-save-status">
          Saved {relativeTime(new Date(status.at).toISOString())}
        </p>
      );
    case "error":
      return (
        <p className="text-xs text-red-400" data-testid="tasks-save-status">
          error: {status.message}
        </p>
      );
  }
}
