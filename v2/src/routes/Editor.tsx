/**
 * /editor — the DAG editor surface.
 *
 * Loads a plan via planLoader, renders it via PlanCanvas. The
 * parent owns the in-memory Plan; PlanCanvas is a controlled
 * component that emits onReorder.
 *
 * The route currently has no save button (separate ticket #40) and
 * no profile picker (separate ticket #39). The Plan is mutable
 * in memory; reloading the page discards changes.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { loadPlan, listPlans, listStepTypes, savePlanMerged } from "../lib/planLoader";
import { listProfileNames } from "../lib/profilesLoader";
import type { Plan, PlanEdge } from "../lib/types";
import { PlanCanvas } from "../components/PlanCanvas";
import { SaveButton } from "../components/SaveButton";
import { detectCycle } from "../components/PlanCanvas";

export default function Editor() {
  const { name } = useParams<{ name?: string }>();
  const navigate = useNavigate();
  const [plan, setPlan] = useState<Plan | null>(null);
  const [originalPlan, setOriginalPlan] = useState<Plan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [planNames, setPlanNames] = useState<string[]>([]);
  const [stepTypes, setStepTypes] = useState<string[]>([]);
  const [profileNames, setProfileNames] = useState<string[]>([]);
  const [newStepId, setNewStepId] = useState("");
  const [newStepType, setNewStepType] = useState("");
  const [addError, setAddError] = useState<string | null>(null);
  // Tracks whether the plan-list load has started; used by the empty
  // state to distinguish "loading" from "empty" (#119).
  const loadingStartedRef = useRef(false);
  const [saveAsOpen, setSaveAsOpen] = useState(false);
  const [saveAsName, setSaveAsName] = useState("");
  const [saveAsError, setSaveAsError] = useState<string | null>(null);

  // Load the profile list once for edit-time step validation.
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

  /**
   * Edit-time plan check (amber, non-blocking): step types not in
   * the registry and profile names that don't exist fail at RUN
   * time today — after the run has started. Lists both while the
   * operator can still fix them.
   */
  const planWarnings = useMemo(() => {
    if (!plan) return [];
    const warnings: string[] = [];
    if (stepTypes.length > 0) {
      for (const s of plan.steps) {
        if (!stepTypes.includes(s.step)) {
          warnings.push(`step "${s.id}": unknown step type "${s.step}"`);
        }
      }
    }
    if (profileNames.length > 0) {
      for (const s of plan.steps) {
        for (const p of s.profiles) {
          if (!profileNames.includes(p)) {
            warnings.push(`step "${s.id}": unknown profile "${p}"`);
          }
        }
      }
    }
    return warnings;
  }, [plan, stepTypes, profileNames]);

  // Load the step registry once for the add-step palette.
  useEffect(() => {
    let cancelled = false;
    listStepTypes()
      .then((types) => {
        if (cancelled) return;
        setStepTypes(types);
        if (types.length > 0) setNewStepType(types[0]);
      })
      .catch(() => {
        // Palette hidden when the CLI is unavailable; the canvas
        // still works for editing existing steps.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Load the plan list on mount so the user can switch plans.
  useEffect(() => {
    loadingStartedRef.current = true;
    let cancelled = false;
    listPlans()
      .then((names) => {
        if (cancelled) return;
        setPlanNames(names);
        // No plan in the URL → the first plan in the list (a
        // project-named default would be wrong for everyone else).
        const initial = name ?? names[0];
        if (!initial) return; // no plans configured yet
        return loadPlan(initial);
      })
      .then((loaded) => {
        if (cancelled || !loaded) return;
        setPlan(loaded);
        setOriginalPlan(loaded);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [name]);

  // All plan mutations use functional setState: canvas handlers
  // like handleNodesDelete fire onStepsChange and onEdgesChange in
  // sequence, and object-form setPlan({...plan, ...}) with a
  // closure-captured plan would let the second call clobber the
  // first (observed: delete removed a step's edges but the node
  // stayed).
  function handleReorder(newSteps: Plan["steps"]) {
    setPlan((prev) => (prev ? { ...prev, steps: newSteps } : prev));
  }

  function handleProfileAdd(stepId: string, profile: string) {
    setPlan((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        steps: prev.steps.map((s) =>
          s.id === stepId && !s.profiles.includes(profile)
            ? { ...s, profiles: [...s.profiles, profile] }
            : s,
        ),
      };
    });
  }

  function handleProfileRemove(stepId: string, profile: string) {
    setPlan((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        steps: prev.steps.map((s) =>
          s.id === stepId
            ? { ...s, profiles: s.profiles.filter((p) => p !== profile) }
            : s,
        ),
      };
    });
  }

  function handleEdgesChange(newEdges: PlanEdge[]) {
    setPlan((prev) => (prev ? { ...prev, edges: newEdges } : prev));
  }

  function handleStepsChange(newSteps: Plan["steps"]) {
    setPlan((prev) => (prev ? { ...prev, steps: newSteps } : prev));
  }

  function handleAddStep() {
    if (!plan) return;
    setAddError(null);
    const id = newStepId.trim();
    if (!id) {
      setAddError("step id is required");
      return;
    }
    if (!/^[a-z0-9_-]+$/.test(id)) {
      setAddError("step id must be lowercase letters, digits, _ or -");
      return;
    }
    if (plan.steps.some((s) => s.id === id)) {
      setAddError(`step id ${id} already exists in this plan`);
      return;
    }
    if (!newStepType) {
      setAddError("pick a step type");
      return;
    }
    const step = { id, step: newStepType, profiles: [] as string[] };
    setPlan({ ...plan, steps: [...plan.steps, step] });
    setNewStepId("");
  }

  // Dirty = in-memory plan differs from the loaded plan. JSON
  // equality is sufficient for v1's JSON-shaped Plan.
  const dirty = !!(plan && originalPlan && JSON.stringify(plan) !== JSON.stringify(originalPlan));

  async function handleSave() {
    if (!plan || !originalPlan || !dirty) return;
    setSaving(true);
    setStatus(null);
    try {
      // Cycle detection: warn but don't block.
      const cycle = plan.edges ? detectCycle(plan.edges) : null;
      await savePlanMerged(plan.name, plan);
      setOriginalPlan(plan);
      if (cycle && cycle.length > 0) {
        setStatus(`Saved with cycle warning: ${cycle.join(" -> ")}`);
      } else {
        setStatus("Saved");
      }
    } catch (e) {
      setStatus(e instanceof Error ? `error: ${e.message}` : String(e));
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveAs() {
    if (!plan) return;
    setSaveAsError(null);
    const newName = saveAsName.trim();
    if (!newName) {
      setSaveAsError("name is required");
      return;
    }
    if (!/^[a-z0-9][a-z0-9_-]*$/.test(newName)) {
      setSaveAsError("name must be lowercase letters, digits, _ or -");
      return;
    }
    if (planNames.includes(newName)) {
      setSaveAsError(`plan "${newName}" already exists`);
      return;
    }
    setSaving(true);
    try {
      await savePlanMerged(newName, { ...plan, name: newName });
      setPlanNames((prev) => [...prev, newName].sort());
      setSaveAsOpen(false);
      setSaveAsName("");
      // Navigate so the URL, plan-select, and dirty baseline all
      // reset against the new plan (the [name] effect reloads it).
      navigate(`/editor/${newName}`);
    } catch (e) {
      setSaveAsError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  if (error) {
    return (
      <div className="space-y-4">
        <h2 className="text-2xl font-bold">Editor</h2>
        <p className="text-red-400" data-testid="editor-error">
          error: {error}
        </p>
      </div>
    );
  }

  // Issue #119: distinguish "loading" from "empty" from "loaded".
  // The prior shape showed "loading..." forever when no plans exist,
  // which is misleading — there is nothing to load. Show a CTA card
  // pointing the operator at `gameplan quickstart` and the CLI.
  // We can detect "empty" by checking planNames: if the loader
  // resolved with [], we never tried to loadPlan, so plan stays null
  // but we know the list is empty.
  if (!plan && error === null && planNames.length === 0 && !loadingStartedRef.current) {
    // Still loading the plan list.
    return (
      <div className="space-y-4">
        <h2 className="text-2xl font-bold">Editor</h2>
        <p className="text-muted-foreground" data-testid="editor-loading">loading...</p>
      </div>
    );
  }
  if (!plan && error === null && planNames.length === 0) {
    // Loaded the plan list and it was empty.
    return (
      <div className="space-y-4" data-testid="editor-empty">
        <h2 className="text-2xl font-bold">Editor</h2>
        <div className="rounded border border-border bg-card p-6">
          <h3 className="text-lg font-semibold">No plans yet</h3>
          <p className="mt-2 text-foreground">
            Create your first workflow from the CLI:
          </p>
          <pre className="mt-3 overflow-x-auto rounded bg-background p-3 font-mono text-sm text-foreground">
{`$ gameplan quickstart
# Or scaffold a specific plan:
$ gameplan plan new my-workflow`}
          </pre>
          <p className="mt-3 text-sm text-muted-foreground">
            After creating a plan, refresh this page to load it. Plans live
            in <code className="rounded bg-background px-1 font-mono text-xs">~/.gameplan/plans/</code>.
          </p>
        </div>
      </div>
    );
  }
  if (!plan) {
    return (
      <div className="space-y-4">
        <h2 className="text-2xl font-bold">Editor</h2>
        <p className="text-muted-foreground" data-testid="editor-loading">loading...</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-2xl font-bold">Editor</h2>
        <SaveButton dirty={dirty} saving={saving} onSave={handleSave} />
        <button
          type="button"
          className="rounded border border-border px-3 py-1 text-sm text-foreground hover:bg-card"
          data-testid="save-as-toggle"
          onClick={() => {
            setSaveAsOpen((v) => !v);
            setSaveAsError(null);
          }}
        >
          Save as…
        </button>
        {saveAsOpen ? (
          <span className="flex items-center gap-2" data-testid="save-as-form">
            <input
              className="rounded border border-border bg-card px-2 py-1 text-sm text-foreground"
              placeholder="new-plan-name"
              data-testid="save-as-name"
              value={saveAsName}
              onChange={(e) => setSaveAsName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleSaveAs();
              }}
            />
            <button
              type="button"
              className="rounded bg-sky-700 px-3 py-1 text-sm text-white hover:bg-sky-600 disabled:opacity-50"
              data-testid="save-as-confirm"
              disabled={saving}
              onClick={handleSaveAs}
            >
              Save copy
            </button>
            {saveAsError ? (
              <span className="text-red-400 text-sm" data-testid="save-as-error">
                {saveAsError}
              </span>
            ) : null}
          </span>
        ) : null}
        {status ? (
          <span
            className={status === "Saved" ? "text-green-400 text-sm" : "text-red-400 text-sm"}
            data-testid="editor-status"
          >
            {status}
          </span>
        ) : null}
        <select
          className="rounded border border-border bg-card px-2 py-1 text-sm text-foreground"
          data-testid="editor-plan-select"
          value={plan.name}
          onChange={(e) => {
            const n = e.target.value;
            loadPlan(n)
              .then((p) => {
                setPlan(p);
                setOriginalPlan(p);
              })
              .catch((err) => {
                setError(err instanceof Error ? err.message : String(err));
              });
          }}
        >
          {planNames.map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
      </div>
      {planWarnings.length > 0 ? (
        <ul
          className="space-y-1 rounded border border-amber-700 bg-amber-900/20 px-3 py-2 text-xs text-amber-300"
          data-testid="plan-warnings"
        >
          {planWarnings.map((w, i) => (
            <li key={i} data-testid="plan-warning">
              ⚠ {w}
            </li>
          ))}
        </ul>
      ) : null}
      {stepTypes.length > 0 ? (
        <div
          className="flex items-center gap-2 rounded border border-border bg-card px-3 py-2"
          data-testid="add-step-bar"
        >
          <span className="text-xs text-muted-foreground">Add step:</span>
          <input
            type="text"
            className="w-40 rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
            placeholder="step_id"
            value={newStepId}
            onChange={(e) => setNewStepId(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") handleAddStep();
            }}
            data-testid="add-step-id"
          />
          <select
            className="rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
            value={newStepType}
            onChange={(e) => setNewStepType(e.target.value)}
            data-testid="add-step-type"
          >
            {stepTypes.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="rounded bg-blue-600 px-3 py-1 text-sm font-semibold text-white hover:bg-blue-700"
            onClick={handleAddStep}
            data-testid="add-step-submit"
          >
            Add
          </button>
          {addError ? (
            <span className="text-xs text-red-400" data-testid="add-step-error">
              {addError}
            </span>
          ) : null}
          <span className="ml-auto text-xs text-muted-foreground">
            Delete a step: right-click the node, or select it and press Delete
          </span>
        </div>
      ) : null}
      <PlanCanvas
        plan={plan}
        onReorder={handleReorder}
        onProfileAdd={handleProfileAdd}
        onProfileRemove={handleProfileRemove}
        onEdgesChange={handleEdgesChange}
        onStepsChange={handleStepsChange}
      />
    </div>
  );
}
