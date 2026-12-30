/**
 * OpenSpecEditor — /openspec/editor/:changeName wizard.
 *
 * Sidebar with artifact status + main editor pane gated by the
 * artifact's ready state. Free-form artifacts (proposal, design)
 * use ArtifactEditor; structured ones (specs, tasks) use their
 * dedicated editors.
 */

import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ask } from "@tauri-apps/plugin-dialog";

import { ArtifactEditor } from "../components/ArtifactEditor";
import { SpecEditor } from "../components/SpecEditor";
import { TasksEditor } from "../components/TasksEditor";
import {
  archive as archiveChange,
  getStatus,
  readArtifact,
  validate as validateChange,
} from "../lib/openspec";
import type { ChangeStatus } from "../lib/openspec";

interface ArtifactBodies {
  proposal: string;
  design: string;
  /** Map from capability name to spec body, e.g. {"tauri-foo": "..."} */
  specs: Record<string, string>;
  tasks: string;
}

const EMPTY_BODIES: ArtifactBodies = {
  proposal: "",
  design: "",
  specs: {},
  tasks: "",
};

type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; status: ChangeStatus; bodies: ArtifactBodies }
  | { kind: "missing" }
  | { kind: "error"; message: string };

type Valid =
  | { kind: "idle" }
  | { kind: "running" }
  | { kind: "ok" }
  | { kind: "fail"; errors: ValidationIssue[] };

interface ValidationIssue {
  level: "ERROR" | "WARNING" | "INFO";
  path?: string;
  message: string;
}

export default function OpenSpecEditor() {
  const { changeName } = useParams<{ changeName: string }>();
  const [searchParams] = useSearchParams();
  // Cross-repo planning: the planner deep-links with ?root=<issue's
  // repo checkout>. Undefined → the bridge's default (gameplan repo).
  const root = searchParams.get("root") ?? undefined;
  const navigate = useNavigate();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [activeArtifact, setActiveArtifact] = useState<string>("proposal");
  const [valid, setValid] = useState<Valid>({ kind: "idle" });
  const [archiving, setArchiving] = useState(false);
  const [archiveError, setArchiveError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    if (!changeName) return;
    setState({ kind: "loading" });
    try {
      const status = (await getStatus(changeName, root)) as unknown as ChangeStatus;
      // The bridge returns the openspec status JSON which may have
      // `artifacts` as either an array or a string-keyed object; the
      // React side treats both as a list keyed by id.
      const bodies = await loadAllBodies(changeName, status, root);
      setState({ kind: "ready", status, bodies });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (/not found|no_openspec_root/i.test(msg)) {
        setState({ kind: "missing" });
      } else {
        setState({ kind: "error", message: msg });
      }
    }
  }, [changeName, root]);

  useEffect(() => {
    reload();
  }, [reload]);

  async function handleValidate() {
    if (!changeName) return;
    setValid({ kind: "running" });
    try {
      // openspec validate --change <name> --json returns a payload
      // shape we don't strictly type (the v1.12 surface varies);
      // treat any shape with "issues" as the structured report,
      // and consider "valid: true" / no issues as success.
      const result = (await validateChange(changeName, root)) as unknown as {
        valid?: boolean;
        issues?: ValidationIssue[];
        items?: { valid: boolean; issues: ValidationIssue[] }[];
      };
      const issues: ValidationIssue[] = (() => {
        if (Array.isArray(result.issues)) return result.issues;
        if (Array.isArray(result.items)) {
          return result.items.flatMap((it) =>
            it.issues.map((iss) => ({ ...iss })),
          );
        }
        return [];
      })();
      const allValid =
        result.valid === true ||
        (result.items?.every((it) => it.valid) ?? false) ||
        issues.filter((i) => i.level === "ERROR").length === 0;
      if (allValid) setValid({ kind: "ok" });
      else setValid({ kind: "fail", errors: issues });
    } catch (e) {
      setValid({
        kind: "fail",
        errors: [
          {
            level: "ERROR",
            message: e instanceof Error ? e.message : String(e),
          },
        ],
      });
    }
  }

  async function handleArchive() {
    if (!changeName) return;
    // Tauri's WKWebView silently swallows `window.confirm` dialogs,
    // so route destructive confirmations through the Tauri dialog plugin.
    const confirmed = await ask(
      `Archive ${changeName}? This moves the change to archive/`,
      { title: "Archive change", kind: "warning", okLabel: "Archive", cancelLabel: "Keep" },
    );
    if (!confirmed) return;
    setArchiving(true);
    setArchiveError(null);
    try {
      await archiveChange(changeName, root);
      navigate("/openspec");
    } catch (e) {
      setArchiveError(e instanceof Error ? e.message : String(e));
      setArchiving(false);
    }
  }

  if (state.kind === "loading") {
    return <p className="text-muted-foreground" data-testid="wizard-loading">Loading...</p>;
  }
  if (state.kind === "missing") {
    return (
      <div className="space-y-2" data-testid="wizard-missing">
        <p className="text-foreground">
          Change <span className="font-mono">{changeName}</span> not found.
        </p>
        <Link to="/openspec" className="text-sm text-sky-400 hover:underline">
          ← Back to dashboard
        </Link>
      </div>
    );
  }
  if (state.kind === "error") {
    return (
      <p className="text-red-400" data-testid="wizard-error">
        error: {state.message}
      </p>
    );
  }

  const { status, bodies } = state;
  const planningComplete = status.isPlanningComplete;
  const activeArtifacts = collectActiveArtifacts(status, bodies);

  return (
    <div className="space-y-4" data-testid="wizard">
      <header className="flex items-center justify-between gap-4 rounded border border-border bg-card px-4 py-3">
        <div>
          <Link to="/openspec" className="text-xs text-sky-400 hover:underline">
            ← Dashboard
          </Link>
          <h2 className="text-2xl font-bold" data-testid="wizard-change-name">
            {changeName}
          </h2>
          <p className="text-xs text-muted-foreground">
            schema: <span className="font-mono">{status.schemaName}</span>
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="rounded border border-border bg-background px-3 py-1 text-sm text-foreground hover:bg-secondary"
            onClick={handleValidate}
            data-testid="validate-button"
          >
            {valid.kind === "running" ? "Validating..." : "Validate"}
          </button>
          <button
            type="button"
            className="rounded bg-green-600 px-3 py-1 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-secondary"
            onClick={handleArchive}
            disabled={!planningComplete || archiving}
            title={
              planningComplete
                ? "Move this change into openspec/changes/archive/"
                : "Complete all artifacts first"
            }
            data-testid="archive-button"
          >
            {archiving ? "Archiving..." : "Archive"}
          </button>
        </div>
      </header>

      {valid.kind === "ok" ? (
        <p
          className="rounded border border-green-700 bg-green-900/30 p-2 text-sm text-green-300"
          data-testid="validate-ok"
        >
          All checks passed.
        </p>
      ) : valid.kind === "fail" ? (
        <ValidationPanel issues={valid.errors} />
      ) : null}

      {archiveError ? (
        <p
          className="rounded border border-red-700 bg-red-900/30 p-2 text-sm text-red-300"
          data-testid="archive-error"
        >
          {archiveError}
        </p>
      ) : null}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-4">
        <aside className="space-y-1 lg:col-span-1">
          {activeArtifacts.map((art) => {
            const isActive = activeArtifact === art.id;
            const disabled = art.status === "blocked" || art.status === "skipped";
            return (
              <button
                key={art.id}
                type="button"
                onClick={() => !disabled && setActiveArtifact(art.id)}
                disabled={disabled}
                title={
                  disabled
                    ? art.status === "skipped"
                      ? "No spec deltas for this change"
                      : `Waiting on ${art.missingDeps?.join(", ")}`
                    : undefined
                }
                className={
                  "w-full rounded border px-3 py-2 text-left text-sm " +
                  (disabled
                    ? "border-border bg-background text-muted-foreground cursor-not-allowed"
                    : isActive
                      ? "border-blue-500 bg-blue-900/30 text-foreground"
                      : "border-border bg-card text-foreground hover:bg-secondary")
                }
                data-testid="artifact-button"
                data-artifact-id={art.id}
                data-artifact-status={art.status}
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono">{art.id}</span>
                  <span className="text-xs text-muted-foreground">
                    {art.status === "done"
                      ? "✓"
                      : art.status === "ready"
                        ? "·"
                        : "×"}
                  </span>
                </div>
              </button>
            );
          })}
        </aside>

        <div className="space-y-4 lg:col-span-3">
          {renderArtifactPane(activeArtifact, changeName!, bodies, root)}
        </div>
      </div>
    </div>
  );
}

interface ActiveArtifact {
  id: string;
  status: "done" | "ready" | "blocked" | "skipped";
  missingDeps?: string[];
}

function collectActiveArtifacts(
  status: ChangeStatus,
  bodies: ArtifactBodies,
): ActiveArtifact[] {
  const base = status.artifacts.map((a) => ({
    id: a.id,
    status: (a.status ?? "blocked") as ActiveArtifact["status"],
    missingDeps: a.missingDeps,
  }));
  // Expand the "specs" artifact into per-capability entries so the
  // operator can edit each spec delta individually. The openspec CLI
  // reports specs as a single glob artifact; the React side breaks
  // it out using the capability names discovered in loadAllBodies.
  const expanded: ActiveArtifact[] = [];
  for (const art of base) {
    if (art.id === "specs" && art.status !== "skipped") {
      for (const cap of Object.keys(bodies.specs)) {
        expanded.push({
          id: `specs/${cap}/spec.md`,
          status: art.status,
          missingDeps: art.missingDeps,
        });
      }
      if (expanded.filter((a) => a.id.startsWith("specs/")).length === 0) {
        // No spec files on disk yet — keep the placeholder so the
        // operator knows the artifact exists but is empty.
        expanded.push(art);
      }
    } else {
      expanded.push(art);
    }
  }
  return expanded;
}

function renderArtifactPane(
  artifactId: string,
  changeName: string,
  bodies: ArtifactBodies,
  root?: string,
) {
  if (artifactId === "proposal") {
    return (
      <ArtifactEditor
        changeName={changeName}
        artifactPath="proposal.md"
        root={root}
        initialBody={bodies.proposal}
        placeholder="# My Proposal\n\n## Why\n\n...\n\n## What Changes\n\n- ...\n"
      />
    );
  }
  if (artifactId === "design") {
    return (
      <ArtifactEditor
        changeName={changeName}
        artifactPath="design.md"
        root={root}
        initialBody={bodies.design}
        placeholder="# Design\n\n## Context\n\n...\n"
      />
    );
  }
  if (artifactId === "tasks") {
    return (
      <TasksEditor
        changeName={changeName}
        artifactPath="tasks.md"
        initialBody={bodies.tasks}
        root={root}
      />
    );
  }
  if (artifactId.startsWith("specs/")) {
    const cap = artifactId.slice("specs/".length).replace(/\/spec\.md$/, "");
    return (
      <SpecEditor
        changeName={changeName}
        artifactPath={artifactId}
        initialBody={bodies.specs[cap] ?? ""}
        root={root}
      />
    );
  }
  return (
    <p className="text-muted-foreground" data-testid="unknown-artifact">
      Unknown artifact: {artifactId}
    </p>
  );
}

function ValidationPanel({ issues }: { issues: ValidationIssue[] }) {
  return (
    <ul
      className="space-y-1 rounded border border-red-700 bg-red-900/30 p-3 text-sm"
      data-testid="validate-fail"
    >
      {issues.map((iss, i) => (
        <li key={i} data-testid="validate-issue" data-level={iss.level}>
          <span className="font-mono text-xs">{iss.level}</span>
          {iss.path ? (
            <span className="ml-2 font-mono text-xs text-foreground">{iss.path}</span>
          ) : null}
          <span className="ml-2 text-foreground">{iss.message}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Load every artifact body the wizard needs. For spec-driven, that's
 * proposal.md, design.md, tasks.md, plus every `specs/<cap>/spec.md`
 * the status object hints at via artifactPaths.
 *
 * Reads in parallel; individual failures fall back to "" so one
 * missing file doesn't blank the whole wizard.
 */
async function loadAllBodies(
  changeName: string,
  status: ChangeStatus,
  root?: string,
): Promise<ArtifactBodies> {
  const readSafe = async (path: string): Promise<string> => {
    try {
      return await readArtifact(changeName, path, root);
    } catch {
      return "";
    }
  };
  // Extract spec capabilities from existingOutputPaths under the
  // "specs" artifactPaths entry. The openspec CLI reports specs as a
  // single glob artifact ("specs/**/*.md") with concrete file paths
  // in existingOutputPaths. Each path like
  // ".../specs/<capability>/spec.md" maps to one capability editor.
  const artifactPaths = status.artifactPaths ?? {};
  const specEntry = artifactPaths["specs"];
  const specCaps: string[] = [];
  if (specEntry?.existingOutputPaths) {
    for (const p of specEntry.existingOutputPaths) {
      const m = /\/specs\/([^/]+)\/spec\.md$/.exec(p);
      if (m) specCaps.push(m[1]);
    }
  }
  const specReads = Object.fromEntries(
    await Promise.all(
      specCaps.map(async (cap) => [cap, await readSafe(`specs/${cap}/spec.md`)] as const),
    ),
  );
  const [proposal, design, tasks] = await Promise.all([
    readSafe("proposal.md"),
    readSafe("design.md"),
    readSafe("tasks.md"),
  ]);
  return { proposal, design, tasks, specs: specReads };
}
