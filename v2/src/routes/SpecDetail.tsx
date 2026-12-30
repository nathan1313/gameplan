/**
 * SpecDetail -- /openspec/spec/:capability route.
 *
 * Read-only raw-markdown viewer for a single long-term capability
 * spec. Three tabs:
 *
 *   - Spec   (default) -- `<capability>/spec.md`
 *   - Delta           -- `<capability>/delta.md`, hidden when missing
 *   - Tasks           -- `<capability>/tasks.md`, hidden when missing
 *
 * The brief explicitly forbids a markdown renderer ("react-markdown
 * is NOT installed. Use `<pre className="font-mono whitespace-pre-wrap
 * text-sm leading-relaxed">`") so we render the file body verbatim
 * inside a `<pre>`. The header carries the capability name + mtime
 * for orientation. A "Back to all specs" link lands back on the
 * dashboard's `/openspec` route.
 *
 * State machine:
 *   - On mount, `readSpec(capability)` is invoked.
 *   - Until it resolves, render a `Loading...` placeholder.
 *   - On `SpecDoc.exists === false`, render an empty-state
 *     ("Spec not found").
 *   - On `SpecDoc.error` set, render a red error banner with the
 *     I/O message. The route never lets the parent's render
 *     boundary catch a thrown error -- the read failure is part of
 *     the happy-path result shape.
 *   - On `readSpec()` itself rejecting (subprocess / IPC
 *     failure), the `error` state holds the reject reason.
 */

import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { readSpec, type SpecDoc } from "../lib/openspecSpec";

type Tab = "spec" | "delta" | "tasks";
type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; doc: SpecDoc }
  | { kind: "missing"; capability: string }
  | { kind: "error"; capability: string; message: string };

export default function SpecDetail() {
  const { capability } = useParams<{ capability: string }>();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [tab, setTab] = useState<Tab>("spec");

  // Reset on capability change so navigating between specs doesn't
  // briefly show the previous doc. The effect below reloads.
  useEffect(() => {
    setState({ kind: "loading" });
    if (!capability) return;
    let cancelled = false;
    (async () => {
      try {
        const doc = await readSpec(capability);
        if (cancelled) return;
        if (!doc.exists) {
          setState({ kind: "missing", capability });
          return;
        }
        if (doc.error) {
          setState({
            kind: "error",
            capability,
            message: doc.error,
          });
          return;
        }
        setState({ kind: "ready", doc });
      } catch (e) {
        if (cancelled) return;
        setState({
          kind: "error",
          capability,
          message: e instanceof Error ? e.message : String(e),
        });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [capability]);

  if (!capability) {
    return (
      <div className="space-y-4" data-testid="spec-detail-missing-capability">
        <p className="rounded border border-red-700 bg-red-900/30 p-3 text-sm text-red-300">
          No capability in URL.
        </p>
        <BackLink />
      </div>
    );
  }

  return (
    <div className="space-y-4" data-testid="spec-detail">
      <BackLink />
      <header className="rounded border border-border bg-card px-4 py-3">
        <h2
          className="font-mono text-2xl font-bold"
          data-testid="spec-detail-title"
        >
          {capability}
        </h2>
        {state.kind === "ready" && state.doc.spec_md ? (
          <p className="text-xs text-muted-foreground">
            long-term capability spec
          </p>
        ) : null}
      </header>

      {state.kind === "loading" ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="spec-detail-loading"
        >
          Loading {capability}…
        </p>
      ) : state.kind === "missing" ? (
        <p
          className="rounded border border-border bg-card p-4 text-sm text-muted-foreground"
          data-testid="spec-detail-not-found"
        >
          Spec not found for capability <span className="font-mono">{capability}</span>.
        </p>
      ) : state.kind === "error" ? (
        <p
          className="rounded border border-red-700 bg-red-900/30 p-3 text-sm text-red-300"
          data-testid="spec-detail-error"
        >
          Failed to read spec: {state.message}
        </p>
      ) : (
        <SpecTabs
          doc={state.doc}
          tab={tab}
          onTabChange={setTab}
        />
      )}
    </div>
  );
}

function BackLink() {
  return (
    <Link
      to="/openspec"
      className="inline-block text-sm text-blue-400 hover:underline"
      data-testid="spec-detail-back-link"
    >
      ← Back to all specs
    </Link>
  );
}

function SpecTabs({
  doc,
  tab,
  onTabChange,
}: {
  doc: SpecDoc;
  tab: Tab;
  onTabChange: (t: Tab) => void;
}) {
  // Hide a tab when its sibling md is missing. The brief calls this
  // out explicitly: "Hide a tab if its md is `null`".
  const tabs: Array<{ id: Tab; label: string; body: string | null }> = [
    { id: "spec", label: "Spec", body: doc.spec_md },
    { id: "delta", label: "Delta", body: doc.delta_md },
    { id: "tasks", label: "Tasks", body: doc.tasks_md },
  ];
  return (
    <div className="space-y-3">
      <div
        className="flex gap-1 border-b border-border"
        data-testid="spec-detail-tabs"
      >
        {tabs.map((t) => {
          // Skip rendering the tab button when the sibling file is
          // absent. The Spec tab is always present (it's the
          // primary body; missing -> the route is in 'missing'
          // state already).
          if (t.body === null) return null;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => onTabChange(t.id)}
              data-testid={`spec-detail-tab-${t.id}`}
              data-active={tab === t.id ? "true" : "false"}
              className={
                "rounded-t px-3 py-1 text-sm " +
                (tab === t.id
                  ? "border-b-2 border-blue-500 text-blue-300"
                  : "text-muted-foreground hover:text-foreground")
              }
            >
              {t.label}
            </button>
          );
        })}
      </div>
      <SpecBody body={tabs.find((t) => t.id === tab)?.body ?? null} tab={tab} />
    </div>
  );
}

function SpecBody({ body, tab }: { body: string | null; tab: Tab }) {
  // Defensive: if the active tab somehow has a null body (race
  // condition between read and re-render), fall back to an empty
  // <pre>. The test suite never exercises this branch.
  const text = body ?? "";
  return (
    <pre
      className="rounded border border-border bg-card p-4 font-mono whitespace-pre-wrap text-sm leading-relaxed text-foreground"
      data-testid={`spec-detail-body-${tab}`}
      data-active-tab={tab}
    >
      {text}
    </pre>
  );
}
