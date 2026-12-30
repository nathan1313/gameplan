/**
 * SpecEditor — structured editor for `specs/<cap>/spec.md`.
 *
 * Each requirement has a name, body, and a list of scenarios.
 * Each scenario has name, WHEN, and THEN. The editor round-trips
 * through parseSpecMarkdown + emitSpecMarkdown so a save preserves
 * exactly what the operator typed.
 */

import { useEffect, useRef, useState } from "react";

import { writeArtifact } from "../lib/openspec";
import { relativeTime } from "../lib/relativeTime";
import {
  emitSpecMarkdown,
  parseSpecMarkdown,
  type ParsedSpec,
  type SpecRequirement,
  type SpecScenario,
  type SpecSection,
  type SpecSectionKind,
} from "../lib/specMarkdown";

interface SpecEditorProps {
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
const SECTION_KINDS: SpecSectionKind[] = ["ADDED", "MODIFIED", "REMOVED"];

export function SpecEditor({
  changeName,
  artifactPath,
  initialBody,
  root,
}: SpecEditorProps) {
  const [parsed, setParsed] = useState<ParsedSpec>(() =>
    parseSpecMarkdown(initialBody),
  );
  const [status, setStatus] = useState<SaveStatus>({ kind: "idle" });
  const dirtyRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  function flushSave(current: ParsedSpec) {
    if (!dirtyRef.current) return;
    dirtyRef.current = false;
    setStatus({ kind: "saving" });
    writeArtifact(changeName, artifactPath, emitSpecMarkdown(current), root)
      .then(() => setStatus({ kind: "saved", at: Date.now() }))
      .catch((e) =>
        setStatus({
          kind: "error",
          message: e instanceof Error ? e.message : String(e),
        }),
      );
  }

  function schedule(next: ParsedSpec) {
    dirtyRef.current = true;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      flushSave(next);
    }, DEBOUNCE_MS);
  }

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  function updateRequirement(
    idxSection: number,
    idxReq: number,
    patch: Partial<SpecRequirement>,
  ) {
    const next: ParsedSpec = {
      preamble: parsed.preamble,
      sections: parsed.sections.map((s, si) =>
        si === idxSection
          ? {
              ...s,
              requirements: s.requirements.map((r, ri) =>
                ri === idxReq ? { ...r, ...patch } : r,
              ),
            }
          : s,
      ),
    };
    setParsed(next);
    schedule(next);
  }

  function updateScenario(
    idxSection: number,
    idxReq: number,
    idxScen: number,
    patch: Partial<SpecScenario>,
  ) {
    const next: ParsedSpec = {
      preamble: parsed.preamble,
      sections: parsed.sections.map((s, si) =>
        si === idxSection
          ? {
              ...s,
              requirements: s.requirements.map((r, ri) =>
                ri === idxReq
                  ? {
                      ...r,
                      scenarios: r.scenarios.map((sc, sci) =>
                        sci === idxScen ? { ...sc, ...patch } : sc,
                      ),
                    }
                  : r,
              ),
            }
          : s,
      ),
    };
    setParsed(next);
    schedule(next);
  }

  function addRequirement(idxSection: number) {
    const next: ParsedSpec = {
      preamble: parsed.preamble,
      sections: parsed.sections.map((s, si) =>
        si === idxSection
          ? {
              ...s,
              requirements: [
                ...s.requirements,
                { name: "new-requirement", body: "", scenarios: [] },
              ],
            }
          : s,
      ),
    };
    setParsed(next);
    schedule(next);
  }

  function addScenario(idxSection: number, idxReq: number) {
    const next: ParsedSpec = {
      preamble: parsed.preamble,
      sections: parsed.sections.map((s, si) =>
        si === idxSection
          ? {
              ...s,
              requirements: s.requirements.map((r, ri) =>
                ri === idxReq
                  ? {
                      ...r,
                      scenarios: [
                        ...r.scenarios,
                        { name: "new-scenario", when: "", then: "" },
                      ],
                    }
                  : r,
              ),
            }
          : s,
      ),
    };
    setParsed(next);
    schedule(next);
  }

  function ensureSection(kind: SpecSectionKind) {
    if (parsed.sections.some((s) => s.kind === kind)) return;
    const next: ParsedSpec = {
      preamble: parsed.preamble,
      sections: [...parsed.sections, { kind, requirements: [] }],
    };
    setParsed(next);
    schedule(next);
  }

  return (
    <div className="space-y-4" data-testid="spec-editor">
      <div className="flex flex-wrap gap-2">
        {SECTION_KINDS.map((kind) => {
          const present = parsed.sections.some((s) => s.kind === kind);
          return (
            <button
              key={kind}
              type="button"
              className={
                "rounded px-2 py-0.5 text-xs " +
                (present
                  ? "bg-secondary text-foreground"
                  : "border border-border text-muted-foreground hover:bg-card")
              }
              onClick={() => ensureSection(kind)}
              data-testid={`spec-section-${kind}`}
              disabled={present}
            >
              {kind}
            </button>
          );
        })}
      </div>
      {parsed.sections.map((s, idxSection) => (
        <SpecSectionBlock
          key={s.kind}
          section={s}
          idxSection={idxSection}
          onReqChange={(idxReq, patch) => updateRequirement(idxSection, idxReq, patch)}
          onScenChange={(idxReq, idxScen, patch) =>
            updateScenario(idxSection, idxReq, idxScen, patch)
          }
          onAddRequirement={() => addRequirement(idxSection)}
          onAddScenario={(idxReq) => addScenario(idxSection, idxReq)}
        />
      ))}
      <SaveStatusView status={status} />
    </div>
  );
}

function SpecSectionBlock({
  section,
  idxSection,
  onReqChange,
  onScenChange,
  onAddRequirement,
  onAddScenario,
}: {
  section: SpecSection;
  idxSection: number;
  onReqChange: (idxReq: number, patch: Partial<SpecRequirement>) => void;
  onScenChange: (
    idxReq: number,
    idxScen: number,
    patch: Partial<SpecScenario>,
  ) => void;
  onAddRequirement: () => void;
  onAddScenario: (idxReq: number) => void;
}) {
  return (
    <div
      className="space-y-3 rounded border border-border bg-card p-3"
      data-testid="spec-section-block"
      data-section-kind={section.kind}
    >
      <h3 className="text-sm font-semibold text-foreground">
        {section.kind} Requirements
      </h3>
      {section.requirements.length === 0 ? (
        <p className="text-xs text-muted-foreground">No requirements yet.</p>
      ) : null}
      {section.requirements.map((r, idxReq) => (
        <div
          key={idxReq}
          className="space-y-2 rounded border border-border bg-background p-2"
          data-testid="spec-requirement"
        >
          <input
            type="text"
            className="w-full rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
            value={r.name}
            onChange={(e) => onReqChange(idxReq, { name: e.target.value })}
            data-testid="spec-requirement-name"
          />
          <textarea
            className="w-full rounded border border-border bg-background p-2 font-mono text-xs text-foreground"
            rows={3}
            value={r.body}
            onChange={(e) => onReqChange(idxReq, { body: e.target.value })}
            placeholder="Requirement body (free-form prose)"
            data-testid="spec-requirement-body"
          />
          <div className="space-y-2">
            {r.scenarios.map((sc, idxScen) => (
              <div
                key={idxScen}
                className="space-y-1 rounded border border-border bg-background p-2"
                data-testid="spec-scenario"
              >
                <input
                  type="text"
                  className="w-full rounded border border-border bg-background px-2 py-1 font-mono text-xs text-foreground"
                  value={sc.name}
                  onChange={(e) => onScenChange(idxReq, idxScen, { name: e.target.value })}
                  data-testid="spec-scenario-name"
                />
                <label className="block">
                  <span className="text-xs text-muted-foreground">WHEN</span>
                  <input
                    type="text"
                    className="mt-0.5 w-full rounded border border-border bg-background px-2 py-1 font-mono text-xs text-foreground"
                    value={sc.when}
                    onChange={(e) => onScenChange(idxReq, idxScen, { when: e.target.value })}
                    data-testid="spec-scenario-when"
                  />
                </label>
                <label className="block">
                  <span className="text-xs text-muted-foreground">THEN</span>
                  <input
                    type="text"
                    className="mt-0.5 w-full rounded border border-border bg-background px-2 py-1 font-mono text-xs text-foreground"
                    value={sc.then}
                    onChange={(e) => onScenChange(idxReq, idxScen, { then: e.target.value })}
                    data-testid="spec-scenario-then"
                  />
                </label>
              </div>
            ))}
            <button
              type="button"
              className="rounded border border-border bg-card px-2 py-0.5 text-xs text-foreground hover:bg-secondary"
              onClick={() => onAddScenario(idxReq)}
              data-testid="spec-add-scenario"
            >
              + Add scenario
            </button>
          </div>
        </div>
      ))}
      <button
        type="button"
        className="rounded border border-border bg-card px-2 py-0.5 text-xs text-foreground hover:bg-secondary"
        onClick={onAddRequirement}
        data-testid="spec-add-requirement"
      >
        + Add requirement
      </button>
    </div>
  );
}

function SaveStatusView({ status }: { status: SaveStatus }) {
  switch (status.kind) {
    case "idle":
      return (
        <p className="text-xs text-muted-foreground" data-testid="spec-save-status">
          No changes yet
        </p>
      );
    case "saving":
      return (
        <p className="text-xs text-muted-foreground" data-testid="spec-save-status">
          Saving...
        </p>
      );
    case "saved":
      return (
        <p className="text-xs text-green-400" data-testid="spec-save-status">
          Saved {relativeTime(new Date(status.at).toISOString())}
        </p>
      );
    case "error":
      return (
        <p className="text-xs text-red-400" data-testid="spec-save-status">
          error: {status.message}
        </p>
      );
  }
}
