/**
 * ProfilePicker — multi-select for step profiles.
 *
 * Each profile chip on a step can be removed via the inline "x"
 * button. The "+ profile" dropdown at the end adds a new one
 * (filtered to profiles not already on the step). Adding fires
 * `onAdd(name)`, removing fires `onRemove(name)`.
 */

import { useEffect, useState } from "react";

import { listProfileNames } from "../lib/profilesLoader";

interface ProfilePickerProps {
  /** Profiles already on the step. */
  selected: string[];
  /** Fired when the user adds a new profile. */
  onAdd: (profileName: string) => void;
  /** Fired when the user removes a profile chip. */
  onRemove: (profileName: string) => void;
}

export function ProfilePicker({ selected, onAdd, onRemove }: ProfilePickerProps) {
  const [profiles, setProfiles] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    listProfileNames()
      .then((names) => {
        if (cancelled) return;
        setProfiles(names);
      })
      .catch(() => {
        // Loader already falls back to a hardcoded list on error.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const remaining = profiles.filter((p) => !selected.includes(p));

  return (
    <div className="flex flex-wrap items-center gap-1" data-testid="profile-picker">
      {selected.map((p) => (
        <span
          key={p}
          className="inline-flex items-center gap-1 rounded bg-secondary px-2 py-0.5 text-xs"
          data-testid="profile-chip"
          data-profile-name={p}
        >
          {p}
          <button
            type="button"
            aria-label={`remove ${p}`}
            data-testid={`profile-chip-remove-${p}`}
            onClick={() => onRemove(p)}
            className="nodrag rounded px-1 text-muted-foreground hover:bg-secondary hover:text-white"
          >
            ×
          </button>
        </span>
      ))}
      {/* nodrag: without it, React Flow starts a node drag on
          mousedown over the select; the onChange then rebuilds the
          node mid-gesture and the mouseup is lost, leaving the node
          stuck to the cursor. */}
      <select
        className="nodrag rounded border border-border bg-background px-2 py-1 text-xs text-foreground"
        data-testid="profile-picker-add"
        disabled={remaining.length === 0}
        onChange={(e) => {
          const name = e.target.value;
          if (name) {
            onAdd(name);
            e.target.value = "";
          }
        }}
      >
        <option value="">+ profile</option>
        {remaining.map((p) => (
          <option key={p} value={p}>
            {p}
          </option>
        ))}
      </select>
    </div>
  );
}
