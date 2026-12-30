/**
 * SaveButton — presentational save button for the editor toolbar.
 *
 * Disabled when the in-memory plan matches the loaded plan
 * (clean state). The parent passes `dirty` and `onSave`.
 */

interface SaveButtonProps {
  dirty: boolean;
  saving: boolean;
  onSave: () => void;
}

export function SaveButton({ dirty, saving, onSave }: SaveButtonProps) {
  return (
    <button
      type="button"
      className="rounded bg-blue-600 px-3 py-1 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-secondary disabled:text-muted-foreground"
      data-testid="save-button"
      data-dirty={dirty ? "true" : "false"}
      disabled={!dirty || saving}
      onClick={onSave}
    >
      {saving ? "Saving..." : "Save"}
    </button>
  );
}
