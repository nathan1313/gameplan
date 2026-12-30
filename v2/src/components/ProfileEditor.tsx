/**
 * ProfileEditor — fully interactive profile editor.
 *
 * Layout: left column = editable form (model picker + prompts +
 * budget + base_url). Right column = live prompt preview against
 * a chosen issue. Top bar = name, Save, Copy.
 *
 * Auto-save: 500ms debounce after the last keystroke. The Rust
 * side's write_profile is a surgical document edit that preserves
 * unknown keys (parameters, hermes_profile, etc.).
 *
 * Validation runs before every save; errors render inline next
 * to the offending field.
 */

import { useEffect, useRef, useState } from "react";

import { ModelPicker, type ModelPickerValue } from "./ModelPicker";
import { PromptPreview } from "./PromptPreview";
import {
  copyProfile,
  deleteProfile,
  listProfileNames,
  saveProfile,
  type HiveWorker,
  type Profile,
} from "../lib/profilesLoader";
import { validateProfile } from "../lib/profileTemplate";

interface ProfileEditorProps {
  /** The profile to edit. If null, shows an empty placeholder. */
  profile: Profile | null;
  /** Notify the parent when save succeeds so the profile list refreshes. */
  onSaved?: (name: string) => void;
  /** Notify the parent when delete succeeds so the profile list refreshes. */
  onDeleted?: (name: string) => void;
}

const DEBOUNCE_MS = 500;

type SaveStatus =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved"; at: number }
  | { kind: "error"; message: string };

interface FormState {
  model_provider: string;
  model_id: string;
  base_url: string;
  budget_usd: string; // string in the input, parsed on save
  system_prompt: string;
  prompt_template: string;
  /** Hive mode: model fields unused; manager + workers drive the fan-out. */
  hive_enabled: boolean;
  hive_manager: string;
  hive_workers: HiveWorker[];
  /** Manager delegation-loop cap; string in the input, parsed on save. */
  hive_max_rounds: string;
}

function formFromProfile(p: Profile | null): FormState {
  return {
    model_provider: p?.model_provider ?? "",
    model_id: p?.model_id ?? "",
    base_url: p?.base_url ?? "",
    budget_usd: p?.budget_usd != null ? String(p.budget_usd) : "",
    system_prompt: p?.system_prompt ?? "",
    prompt_template: p?.prompt_template ?? "",
    hive_enabled: p?.hive != null,
    hive_manager: p?.hive?.manager ?? "",
    // Stamp each worker with a deterministic id derived from its
    // content. React uses it as the row key, so removing a row keeps
    // the surviving DOM nodes (and their input value, focus,
    // selection) bound to the correct worker. See H12 in
    // gameplan-qa-report.md.
    hive_workers:
      p?.hive?.workers.map((w) => ({ ...w, id: hiveWorkerId(w) })) ?? [],
    hive_max_rounds: String(p?.hive?.max_rounds ?? 6),
  };
}

/**
 * Deterministic id for a hive worker, derived from its `profile` +
 * `role` content. Stable across re-loads from disk (so server- and
 * client-rendered trees reconcile onto the same React fiber). Empty
 * workers (added but never filled) get an id derived from the empty
 * tuple — that's fine, because `addWorker()` also stamps a unique
 * id on every newly-created row.
 */
function hiveWorkerId(w: { profile: string; role: string }): string {
  return `hw-${djb2(`${w.profile}\u0000${w.role}`)}`;
}

/** Small, dependency-free string hash. Output is base36, 7 chars. */
function djb2(s: string): string {
  let h = 5381;
  for (let i = 0; i < s.length; i++) {
    h = ((h << 5) + h + s.charCodeAt(i)) | 0;
  }
  return (h >>> 0).toString(36);
}

/** Monotonic counter — used so newly-added empty workers are unique. */
let nextWorkerSeq = 0;
function freshWorkerId(): string {
  nextWorkerSeq += 1;
  return `hw-new-${nextWorkerSeq.toString(36)}`;
}

export function ProfileEditor({ profile, onSaved, onDeleted }: ProfileEditorProps) {
  const [form, setForm] = useState<FormState>(() => formFromProfile(profile));
  const [status, setStatus] = useState<SaveStatus>({ kind: "idle" });
  const [copyError, setCopyError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const dirtyRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // formRef shadows `form` so flushSave (called by the debounced
  // setTimeout) reads the latest values, not the closure-captured
  // stale snapshot from when the timer was scheduled.
  const formRef = useRef<FormState>(form);
  formRef.current = form;
  // profileRef shadows `profile` so the unmount-flush effect (deps
  // = []) doesn't capture a stale closure. If the operator mounts
  // on profile A, switches to B, edits B's form, then closes the
  // tab, the cleanup must write under B's name — not A's. See
  // ProfileEditor.test.tsx > "unmount-flush writes under the
  // CURRENT profile's name".
  const profileRef = useRef<Profile | null>(profile);
  profileRef.current = profile;
  // Auto-fill base_url from the catalog's `api` for the chosen
  // provider, but only if the operator hasn't typed in the field
  // themselves since picking a provider.
  const [baseUrlManuallyEdited, setBaseUrlManuallyEdited] = useState(false);
  // Existing profile names feed the hive member pickers (datalist
  // autocomplete over free text — member names must be exact).
  const [profileNames, setProfileNames] = useState<string[]>([]);
  useEffect(() => {
    let cancelled = false;
    listProfileNames()
      .then((names) => {
        if (!cancelled) setProfileNames(names);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  // When the parent selects a new profile, reset the form state
  // and the dirty flag.
  useEffect(() => {
    setForm(formFromProfile(profile));
    setStatus({ kind: "idle" });
    setFieldErrors({});
    setCopyError(null);
    setDeleteError(null);
    setConfirmingDelete(false);
    setBaseUrlManuallyEdited(false);
    dirtyRef.current = false;
  }, [profile]);

  function update<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
    dirtyRef.current = true;
    if (key === "base_url") {
      setBaseUrlManuallyEdited(true);
    }
    scheduleSave();
  }

  function updateModelPicker(next: ModelPickerValue) {
    // Provider / model changes only.
    setForm((prev) => ({
      ...prev,
      model_provider: next.model_provider,
      model_id: next.model_id,
      base_url: baseUrlManuallyEdited ? prev.base_url : next.base_url,
    }));
    dirtyRef.current = true;
    scheduleSave();
  }

  function onBaseUrlChange(next: string) {
    // The base_url input is a clean override: the operator typing
    // it is an explicit "I know what I'm doing" signal. Mark it
    // manually-edited and update the form directly.
    setBaseUrlManuallyEdited(true);
    setForm((prev) => ({ ...prev, base_url: next }));
    dirtyRef.current = true;
    scheduleSave();
  }

  function setHiveEnabled(enabled: boolean) {
    setForm((prev) => ({ ...prev, hive_enabled: enabled }));
    dirtyRef.current = true;
    scheduleSave();
  }

  function updateWorker(index: number, patch: Partial<HiveWorker>) {
    setForm((prev) => ({
      ...prev,
      hive_workers: prev.hive_workers.map((w, i) =>
        i === index ? { ...w, ...patch } : w,
      ),
    }));
    dirtyRef.current = true;
    scheduleSave();
  }

  function addWorker() {
    setForm((prev) => ({
      ...prev,
      // freshWorkerId() gives each new empty row a distinct React
      // key so the input field doesn't get its value/focus/selection
      // recycled from a prior sibling.
      hive_workers: [
        ...prev.hive_workers,
        { profile: "", role: "", id: freshWorkerId() },
      ],
    }));
    dirtyRef.current = true;
    scheduleSave();
  }

  function removeWorker(index: number) {
    setForm((prev) => ({
      ...prev,
      hive_workers: prev.hive_workers.filter((_, i) => i !== index),
    }));
    dirtyRef.current = true;
    scheduleSave();
  }

  /**
   * Edit-time member check (amber, non-blocking): a manager/worker
   * name that isn't an existing profile is almost always a typo.
   * The run-time pre-validation catches it otherwise — but only
   * after a manager turn has been paid for. Empty names and the
   * profile being edited are exempt.
   */
  function unknownMember(name: string): boolean {
    const n = name.trim();
    return (
      n !== "" &&
      profileNames.length > 0 &&
      !profileNames.includes(n) &&
      n !== profile?.name
    );
  }

  function scheduleSave() {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      if (dirtyRef.current) flushSave({ quiet: true });
    }, DEBOUNCE_MS);
  }

  async function flushSave(opts: { quiet?: boolean } = {}) {
    // Read profile from profileRef, not the closure, so a stale
    // unmount-flush (deps=[] captures the first render's closure)
    // targets the currently-selected profile. See profileRef
    // declaration above + ProfileEditor.test.tsx > "unmount-flush
    // writes under the CURRENT profile's name".
    const target = profileRef.current;
    if (!dirtyRef.current || !target) return;
    dirtyRef.current = false;
    // Validate before save. The Rust side also refuses to write
    // empty required fields, but we want the error to render
    // inline next to the offending field rather than as a
    // generic status.
    const current = formRef.current;
    const candidate: Profile = {
      name: target.name,
      model_provider: current.model_provider,
      model_id: current.model_id,
      base_url: current.base_url.trim() ? current.base_url : undefined,
      system_prompt: current.system_prompt,
      prompt_template: current.prompt_template,
      // Empty budget input = uncapped (subscription models). The
      // null flows to the Rust write, which REMOVES the on-disk
      // budget_usd key. A non-empty garbage value becomes NaN and
      // is caught by validateProfile.
      budget_usd:
        current.budget_usd.trim() === "" ? null : Number(current.budget_usd),
      // Hive mode: manager + non-empty workers. Empty worker rows
      // (added but never filled) are dropped on save. When hive is
      // off, `hive: null` makes the Rust write REMOVE any on-disk
      // hive block.
      hive: current.hive_enabled
        ? {
            manager: current.hive_manager,
            // Strip the client-only `id` field before sending — Rust
            // serializes HiveWorker as {profile, role} and an extra
            // key would either get persisted into YAML or rejected
            // by serde. The id is purely for React reconciliation.
            workers: current.hive_workers
              .filter((w) => w.profile.trim() !== "")
              .map(({ profile, role }) => ({ profile, role })),
            // Empty input → default 6; a literal 0 or garbage must
            // reach validateProfile as an error, not be masked.
            max_rounds:
              current.hive_max_rounds.trim() === ""
                ? 6
                : Number.isNaN(Number(current.hive_max_rounds))
                  ? 0
                  : Number(current.hive_max_rounds),
          }
        : null,
    };
    const errors = validateProfile(candidate);
    if (errors.length > 0) {
      // Toggling hive mode on starts with an intentionally-empty
      // manager/worker set — the 500ms auto-save must not scream
      // "2 validation errors" before the operator has typed
      // anything. Quiet flush (debounce path) skips the save
      // silently; the explicit Save button stays loud.
      const onlyHiveIncomplete =
        opts.quiet === true &&
        errors.every(
          (e) =>
            e.field === "hive" &&
            (e.message === "hive manager is required" ||
              e.message === "hive requires at least one worker"),
        );
      if (onlyHiveIncomplete) {
        dirtyRef.current = true; // still needs saving once filled
        return;
      }
      const byField: Record<string, string> = {};
      for (const e of errors) byField[e.field] = e.message;
      setFieldErrors(byField);
      setStatus({
        kind: "error",
        message: `${errors.length} validation error${errors.length === 1 ? "" : "s"}`,
      });
      // Re-mark dirty so the next edit re-validates and re-saves.
      dirtyRef.current = true;
      return;
    }
    setFieldErrors({});
    setStatus({ kind: "saving" });
    try {
      await saveProfile(target.name, candidate);
      setStatus({ kind: "saved", at: Date.now() });
      onSaved?.(target.name);
    } catch (e) {
      setStatus({
        kind: "error",
        message: e instanceof Error ? e.message : String(e),
      });
      // Stay dirty so the operator can retry after fixing the
      // underlying cause.
      dirtyRef.current = true;
    }
  }

  async function handleCopy() {
    if (!profile) return;
    setCopyError(null);
    const dst = `${profile.name}-copy`;
    try {
      await copyProfile(profile.name, dst);
      onSaved?.(dst);
    } catch (e) {
      setCopyError(e instanceof Error ? e.message : String(e));
    }
  }

  async function handleDelete() {
    if (!profile) return;
    if (!confirmingDelete) {
      setConfirmingDelete(true);
      return;
    }
    setDeleteError(null);
    try {
      await deleteProfile(profile.name);
      onDeleted?.(profile.name);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : String(e));
      setConfirmingDelete(false);
    }
  }

  // Flush on unmount so a tab switch doesn't lose pending edits.
  // Read profile from profileRef, not the closure, so the cleanup
  // always targets the currently-selected profile — even after the
  // parent re-rendered with a different profile prop.
  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
      if (dirtyRef.current && profileRef.current) {
        flushSave();
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!profile) {
    return (
      <div
        className="rounded border border-border bg-card p-4 text-muted-foreground"
        data-testid="profile-editor-empty"
      >
        Select a profile from the list to edit it.
      </div>
    );
  }

  return (
    <div
      className="grid grid-cols-1 gap-4 lg:grid-cols-2"
      data-testid="profile-editor"
    >
      <div className="space-y-4" data-testid="profile-editor-form">
        <div className="flex items-center justify-between">
          <h3 className="text-lg font-semibold" data-testid="profile-name">
            {profile.name}
          </h3>
          <div className="flex items-center gap-2">
            <button
              type="button"
              className="rounded border border-border bg-background px-3 py-1 text-sm text-foreground hover:bg-secondary"
              onClick={handleCopy}
              data-testid="copy-profile"
            >
              Copy
            </button>
            <button
              type="button"
              className={
                confirmingDelete
                  ? "rounded border border-red-600 bg-red-900/40 px-3 py-1 text-sm text-red-200 hover:bg-red-900/60"
                  : "rounded border border-border bg-background px-3 py-1 text-sm text-foreground hover:bg-secondary"
              }
              onClick={handleDelete}
              data-testid="delete-profile"
            >
              {confirmingDelete ? "Confirm delete" : "Delete"}
            </button>
            <button
              type="button"
              className="rounded bg-blue-600 px-3 py-1 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-secondary"
              onClick={() => {
                if (timerRef.current) clearTimeout(timerRef.current);
                timerRef.current = null;
                dirtyRef.current = true;
                flushSave();
              }}
              data-testid="save-profile"
            >
              Save
            </button>
          </div>
        </div>
        {copyError ? (
          <p
            className="rounded border border-red-700 bg-red-900/30 p-2 text-xs text-red-300"
            data-testid="copy-error"
          >
            {copyError}
          </p>
        ) : null}
        {deleteError ? (
          <p
            className="rounded border border-red-700 bg-red-900/30 p-2 text-xs text-red-300"
            data-testid="delete-error"
          >
            {deleteError}
          </p>
        ) : null}
        <SaveStatusView status={status} />

        <label className="flex items-center gap-2 text-sm text-foreground">
          <input
            type="checkbox"
            data-testid="hive-toggle"
            checked={form.hive_enabled}
            onChange={(e) => setHiveEnabled(e.target.checked)}
          />
          Hive profile (parallel workers + manager synthesis)
        </label>

        {form.hive_enabled ? (
          <div
            className="space-y-3 rounded border border-border bg-background/50 p-3"
            data-testid="hive-section"
          >
            <p className="text-xs text-muted-foreground">
              The manager drives a delegation loop: it reviews the task,
              decides which workers (if any) should fire, and can
              re-delegate with feedback — workers keep their sessions, so
              rework builds on prior attempts. Unneeded workers never run.
              Members are existing profile names — the manager member
              supplies the routing model, this profile&apos;s system prompt
              supplies the output contract.
            </p>
            <datalist id="hive-member-names">
              {profileNames
                .filter((n) => n !== profile?.name)
                .map((n) => (
                  <option key={n} value={n} />
                ))}
            </datalist>
            <label className="block">
              <span className="text-sm text-foreground">Manager profile</span>
              <input
                type="text"
                list="hive-member-names"
                className="mt-1 w-full rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
                data-testid="hive-manager"
                value={form.hive_manager}
                onChange={(e) => update("hive_manager", e.target.value)}
                placeholder="my-coder-m3"
              />
              {unknownMember(form.hive_manager) ? (
                <p className="mt-1 text-xs text-amber-400" data-testid="hive-manager-unknown">
                  not an existing profile
                </p>
              ) : null}
            </label>
            <label className="block">
              <span className="text-sm text-foreground">
                Max delegation rounds (default 6)
              </span>
              <input
                type="number"
                min={1}
                step={1}
                className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
                data-testid="hive-max-rounds"
                value={form.hive_max_rounds}
                onChange={(e) => update("hive_max_rounds", e.target.value)}
              />
            </label>
            <div className="space-y-2" data-testid="hive-workers">
              {form.hive_workers.map((w, i) => {
                // Stable per-row identity — falls back to the index
                // only if some legacy path forgot to stamp `id`. See
                // H12 in gameplan-qa-report.md.
                const key = w.id ?? i;
                return (
                <div key={key} className="flex items-center gap-2" data-testid="hive-worker-row">
                  <input
                    type="text"
                    list="hive-member-names"
                    className="flex-1 rounded border border-border bg-background px-2 py-1 font-mono text-xs text-foreground"
                    data-testid={`hive-worker-profile-${i}`}
                    value={w.profile}
                    onChange={(e) => updateWorker(i, { profile: e.target.value })}
                    placeholder="profile"
                  />
                  {unknownMember(w.profile) ? (
                    <span
                      className="text-xs text-amber-400"
                      data-testid={`hive-worker-unknown-${i}`}
                      title="not an existing profile"
                    >
                      ⚠
                    </span>
                  ) : null}
                  <input
                    type="text"
                    className="flex-1 rounded border border-border bg-background px-2 py-1 text-xs text-foreground"
                    data-testid={`hive-worker-role-${i}`}
                    value={w.role}
                    onChange={(e) => updateWorker(i, { role: e.target.value })}
                    placeholder="role (e.g. skeptic)"
                  />
                  <button
                    type="button"
                    className="rounded border border-border px-2 py-1 text-xs text-foreground hover:bg-card"
                    data-testid={`hive-worker-remove-${i}`}
                    onClick={() => removeWorker(i)}
                    aria-label={`remove worker ${i}`}
                  >
                    ×
                  </button>
                </div>
                );
              })}
            </div>
            <button
              type="button"
              className="rounded border border-border px-3 py-1 text-xs text-foreground hover:bg-card"
              data-testid="hive-add-worker"
              onClick={addWorker}
            >
              + worker
            </button>
            {fieldErrors.hive ? (
              <p className="text-xs text-red-400" data-testid="hive-error">
                {fieldErrors.hive}
              </p>
            ) : null}
          </div>
        ) : (
          <>
            <ModelPicker
              value={{
                model_provider: form.model_provider,
                model_id: form.model_id,
                base_url: form.base_url,
              }}
              onChange={updateModelPicker}
              onBaseUrlChange={onBaseUrlChange}
              baseUrlManuallyEdited={baseUrlManuallyEdited}
            />
            {fieldErrors.model_provider || fieldErrors.model_id || fieldErrors.base_url ? (
              <ul
                className="space-y-1 rounded border border-red-700 bg-red-900/30 p-2 text-xs text-red-300"
                data-testid="model-picker-validation"
              >
                {fieldErrors.model_provider ? (
                  <li>model_provider: {fieldErrors.model_provider}</li>
                ) : null}
                {fieldErrors.model_id ? (
                  <li>model_id: {fieldErrors.model_id}</li>
                ) : null}
                {fieldErrors.base_url ? (
                  <li>base_url: {fieldErrors.base_url}</li>
                ) : null}
              </ul>
            ) : null}
          </>
        )}

        <label className="block">
          <span className="text-sm text-foreground">
            Budget (USD — optional, empty = no cap)
          </span>
          <input
            type="number"
            min={0}
            step="0.01"
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
            data-testid="budget-input"
            value={form.budget_usd}
            onChange={(e) => update("budget_usd", e.target.value)}
          />
          {fieldErrors.budget_usd ? (
            <p className="mt-1 text-xs text-red-400" data-testid="budget-error">
              {fieldErrors.budget_usd}
            </p>
          ) : null}
        </label>

        <label className="block">
          <span className="text-sm text-foreground">System prompt</span>
          <textarea
            className="mt-1 w-full rounded border border-border bg-background p-2 font-mono text-xs text-foreground"
            rows={8}
            data-testid="system-prompt"
            value={form.system_prompt}
            onChange={(e) => update("system_prompt", e.target.value)}
          />
          {fieldErrors.system_prompt ? (
            <p className="mt-1 text-xs text-red-400" data-testid="system-prompt-error">
              {fieldErrors.system_prompt}
            </p>
          ) : null}
        </label>

        <label className="block">
          <span className="text-sm text-foreground">Prompt template</span>
          <textarea
            className="mt-1 w-full rounded border border-border bg-background p-2 font-mono text-xs text-foreground"
            rows={6}
            data-testid="prompt-template"
            value={form.prompt_template}
            onChange={(e) => update("prompt_template", e.target.value)}
          />
          {fieldErrors.prompt_template ? (
            <p className="mt-1 text-xs text-red-400" data-testid="prompt-template-error">
              {fieldErrors.prompt_template}
            </p>
          ) : null}
        </label>
      </div>

      <div data-testid="profile-editor-preview">
        <PromptPreview promptTemplate={form.prompt_template} />
      </div>
    </div>
  );
}

function SaveStatusView({ status }: { status: SaveStatus }) {
  if (status.kind === "idle") {
    return (
      <p
        className="text-xs text-muted-foreground"
        data-testid="save-status"
      >
        No changes yet
      </p>
    );
  }
  if (status.kind === "saving") {
    return (
      <p className="text-xs text-muted-foreground" data-testid="save-status">
        Saving...
      </p>
    );
  }
  if (status.kind === "error") {
    return (
      <p
        className="rounded border border-red-700 bg-red-900/30 p-2 text-xs text-red-300"
        data-testid="save-status"
      >
        {status.message}
      </p>
    );
  }
  // saved
  const sec = Math.max(1, Math.round((Date.now() - status.at) / 1000));
  return (
    <p className="text-xs text-green-400" data-testid="save-status">
      Saved {sec === 1 ? "just now" : `${sec}s ago`}
    </p>
  );
}
