/**
 * ArtifactEditor — plain textarea editor with debounced auto-save.
 * Used for proposal.md and design.md (anything that's free-form
 * prose). Specs and Tasks use the structured editors.
 *
 * Auto-save fires 500ms after the last keystroke, or immediately on
 * blur. Save status ("Saved 3s ago" / "error: <msg>") renders below
 * the textarea.
 */

import { useEffect, useRef, useState } from "react";

import { writeArtifact } from "../lib/openspec";
import { relativeTime } from "../lib/relativeTime";

interface ArtifactEditorProps {
  changeName: string;
  artifactPath: string;
  /** Initial body (already loaded from disk). */
  initialBody: string;
  /** Optional project root passed to the write call. */
  root?: string;
  /** Optional placeholder shown when the file doesn't exist yet. */
  placeholder?: string;
}

type SaveStatus =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved"; at: number }
  | { kind: "error"; message: string };

const DEBOUNCE_MS = 500;

export function ArtifactEditor({
  changeName,
  artifactPath,
  initialBody,
  root,
  placeholder,
}: ArtifactEditorProps) {
  const [body, setBody] = useState(initialBody);
  const [status, setStatus] = useState<SaveStatus>({ kind: "idle" });
  const dirtyRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Debounced save: 500ms after the last keystroke.
  function scheduleSave() {
    dirtyRef.current = true;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      if (dirtyRef.current) flushSave();
    }, DEBOUNCE_MS);
  }

  async function flushSave() {
    if (!dirtyRef.current) return;
    dirtyRef.current = false;
    setStatus({ kind: "saving" });
    try {
      await writeArtifact(changeName, artifactPath, body, root);
      setStatus({ kind: "saved", at: Date.now() });
    } catch (e) {
      setStatus({
        kind: "error",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }

  function onChange(e: React.ChangeEvent<HTMLTextAreaElement>) {
    setBody(e.target.value);
    scheduleSave();
  }

  function onBlur() {
    // Flush immediately so the operator sees "Saved" if they tab away.
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    if (dirtyRef.current) flushSave();
  }

  // Flush on unmount so a tab switch doesn't lose pending edits.
  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
      if (dirtyRef.current) {
        // Fire-and-forget; we can't await during unmount.
        writeArtifact(changeName, artifactPath, body, root).catch(() => {});
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="space-y-2" data-testid="artifact-editor">
      <textarea
        className="block w-full rounded border border-border bg-background p-3 font-mono text-sm text-foreground"
        rows={20}
        value={body}
        onChange={onChange}
        onBlur={onBlur}
        placeholder={placeholder}
        data-testid="artifact-editor-body"
      />
      <SaveStatusView status={status} />
    </div>
  );
}

function SaveStatusView({ status }: { status: SaveStatus }) {
  switch (status.kind) {
    case "idle":
      return (
        <p className="text-xs text-muted-foreground" data-testid="artifact-save-status">
          No changes yet
        </p>
      );
    case "saving":
      return (
        <p className="text-xs text-muted-foreground" data-testid="artifact-save-status">
          Saving...
        </p>
      );
    case "saved":
      return (
        <p className="text-xs text-green-400" data-testid="artifact-save-status">
          Saved {relativeTime(new Date(status.at).toISOString())}
        </p>
      );
    case "error":
      return (
        <p className="text-xs text-red-400" data-testid="artifact-save-status">
          error: {status.message}
        </p>
      );
  }
}
