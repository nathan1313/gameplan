/**
 * PromptPreview — live-render of the current prompt_template with
 * state variables substituted. Source of issues is the gh CLI
 * (matches how gameplan's own step code does it).
 *
 * No issue ref -> shows the raw template.
 * Valid ref -> fetch via gh, render with substituted state.
 * Bad ref / gh error -> "preview unavailable".
 */

import { useEffect, useState } from "react";

import { fetchIssueGh } from "../lib/profilesLoader";
import {
  parseIssueRef,
  renderTemplate,
  type IssueContext,
} from "../lib/profileTemplate";

interface PromptPreviewProps {
  promptTemplate: string;
}

export function PromptPreview({ promptTemplate }: PromptPreviewProps) {
  const [ref, setRef] = useState("");
  const [issue, setIssue] = useState<IssueContext | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // Debounced fetch: re-fetch when ref changes, not on every keystroke.
  useEffect(() => {
    const parsed = parseIssueRef(ref);
    if (!parsed) {
      setIssue(null);
      setError(null);
      return;
    }
    if (parsed.number === issue?.number && parsed.repo === issue.repo) {
      return; // already have it
    }
    setLoading(true);
    setError(null);
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      fetchIssueGh(parsed.repo, parsed.number)
        .then((gh) => {
          if (ctrl.signal.aborted) return;
          setIssue({
            repo: parsed.repo,
            number: gh.number,
            title: gh.title,
            body: gh.body,
          });
        })
        .catch((e) => {
          if (ctrl.signal.aborted) return;
          setError(e instanceof Error ? e.message : String(e));
          setIssue(null);
        })
        .finally(() => {
          if (!ctrl.signal.aborted) setLoading(false);
        });
    }, 350);
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
    // We intentionally don't depend on `issue` here — the read is
    // inside the .then. eslint can't see that, so suppress.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref]);

  // Re-render whenever the template or fetched issue changes.
  const rendered = renderTemplate(promptTemplate, issue ?? {});

  return (
    <div className="space-y-2" data-testid="prompt-preview">
      <h3 className="text-sm font-semibold text-foreground">Live preview</h3>
      <input
        type="text"
        className="w-full rounded border border-border bg-background px-2 py-1 font-mono text-xs text-foreground"
        placeholder="owner/repo#123 (e.g. example/project#596)"
        value={ref}
        onChange={(e) => setRef(e.target.value)}
        data-testid="preview-ref"
      />
      {loading ? (
        <p
          className="rounded border border-border bg-background p-2 font-mono text-xs text-muted-foreground"
          data-testid="preview-loading"
        >
          fetching issue...
        </p>
      ) : error ? (
        <p
          className="rounded border border-red-700 bg-red-900/30 p-2 font-mono text-xs text-red-300"
          data-testid="preview-error"
        >
          preview unavailable: {error}
        </p>
      ) : (
        <pre
          className="max-h-96 overflow-auto whitespace-pre-wrap rounded border border-border bg-background p-2 font-mono text-xs text-foreground"
          data-testid="preview-rendered"
        >
          {rendered || "(empty template)"}
        </pre>
      )}
    </div>
  );
}
