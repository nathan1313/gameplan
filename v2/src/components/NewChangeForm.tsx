/**
 * NewChangeForm — the dashboard's "create a change" panel.
 * Submits by calling openspec_new_change via the loader's invoke,
 * then navigates to /openspec/editor/<name> on success.
 */

import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { newChange } from "../lib/openspec";

interface NewChangeFormProps {
  /** Optional project root passed through to the newChange call. */
  root?: string;
  /** Re-fetch the dashboard data on success so the new change appears. */
  onCreated?: () => void | Promise<void>;
  /**
   * Disable the form while the existing changes list is loading.
   * Issue #122: prevents the operator from creating a duplicate change
   * they can't yet see (the new form was visible during the initial
   * listChanges() fetch, so two clicks could create two "v3-foo"s).
   */
  disabled?: boolean;
}

export function NewChangeForm({ root, onCreated, disabled }: NewChangeFormProps) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [goal, setGoal] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Disallow obvious bad inputs at the client; the Rust side
  // re-validates (path traversal etc.).
  const nameValid = /^[a-zA-Z0-9._-]+$/.test(name) && name.length > 0;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!nameValid || submitting || disabled) return;
    setSubmitting(true);
    setError(null);
    try {
      await newChange({
        name,
        goal: goal.trim() || undefined,
        root,
      });
      if (onCreated) await onCreated();
      navigate(`/openspec/editor/${encodeURIComponent(name)}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="space-y-2 rounded border border-border bg-card p-3"
      data-testid="new-change-form"
    >
      <h3 className="text-sm font-semibold text-foreground">New change</h3>
      <label className="block">
        <span className="text-xs text-muted-foreground">Name</span>
        <input
          type="text"
          className="mt-1 w-full rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
          placeholder="v3-my-feature"
          data-testid="new-change-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          disabled={submitting || disabled}
        />
      </label>
      <label className="block">
        <span className="text-xs text-muted-foreground">Goal (optional)</span>
        <input
          type="text"
          className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
          placeholder="why this change exists"
          data-testid="new-change-goal"
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          disabled={submitting || disabled}
        />
      </label>
      <button
        type="submit"
        className="w-full rounded bg-blue-600 px-3 py-1 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-secondary"
        data-testid="new-change-submit"
        disabled={!nameValid || submitting || disabled}
      >
        {submitting ? "Creating..." : "Create"}
      </button>
      {error ? (
        <p className="text-xs text-red-400" data-testid="new-change-error">
          {error}
        </p>
      ) : null}
    </form>
  );
}
