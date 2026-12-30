/**
 * ModelPicker — coupled provider + model dropdowns sourced from
 * the hermes model catalog. base_url auto-fills from the chosen
 * provider but stays editable.
 */

import { useEffect, useMemo, useState } from "react";

import { listHermesModels, type CatalogProvider } from "../lib/profilesLoader";

export interface ModelPickerValue {
  model_provider: string;
  model_id: string;
  base_url: string;
}

interface ModelPickerProps {
  value: ModelPickerValue;
  /** Notified when the operator picks provider or model. */
  onChange: (next: ModelPickerValue) => void;
  /** Notified specifically when the base_url input changes. */
  onBaseUrlChange: (next: string) => void;
  /** Manual base_url overrides suppress auto-fill. */
  baseUrlManuallyEdited: boolean;
}

export function ModelPicker({
  value,
  onChange,
  onBaseUrlChange,
  baseUrlManuallyEdited,
}: ModelPickerProps) {
  const [providers, setProviders] = useState<CatalogProvider[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    listHermesModels()
      .then((p) => setProviders(p))
      .catch((e) => setLoadError(String(e)));
  }, []);

  const selectedProvider = useMemo(
    () => providers.find((p) => p.id === value.model_provider) ?? null,
    [providers, value.model_provider],
  );

  const modelList = selectedProvider?.models ?? [];
  const currentModelKnown = modelList.some((m) => m.id === value.model_id);

  // #121: catalog fallback. If listHermesModels fails OR returns an
  // empty list (e.g. running in browser preview without the Rust
  // runtime, or a fresh install with no cached catalog), the operator
  // can still edit the profile by typing provider + model id directly.
  // The manual entry round-trips through save_profile and is replaced
  // by the dropdown automatically once the catalog recovers.
  const catalogUnavailable = loadError !== null || providers.length === 0;

  return (
    <div className="space-y-2" data-testid="model-picker">
      {loadError ? (
        <p className="text-xs text-red-400" data-testid="model-picker-error">
          catalog load failed: {loadError}
        </p>
      ) : null}
      {catalogUnavailable ? (
        <p
          className="rounded border border-yellow-700 bg-yellow-900/30 p-2 text-xs text-yellow-300"
          data-testid="model-picker-fallback-hint"
        >
          Model catalog unavailable. Enter provider + model id by hand; the
          next catalog sync will replace your entry.
        </p>
      ) : null}
      <div className="grid grid-cols-2 gap-2">
        <label className="block">
          <span className="text-xs text-muted-foreground">Provider</span>
          {catalogUnavailable ? (
            <input
              type="text"
              className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
              data-testid="provider-input"
              placeholder="e.g. openai, anthropic, ollama"
              value={value.model_provider}
              onChange={(e) =>
                onChange({ ...value, model_provider: e.target.value })
              }
            />
          ) : (
            <select
              className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
              data-testid="provider-select"
              value={value.model_provider}
              onChange={(e) => {
                const providerId = e.target.value;
                const provider = providers.find((p) => p.id === providerId);
                onChange({
                  model_provider: providerId,
                  model_id: "",
                  base_url: baseUrlManuallyEdited
                    ? value.base_url
                    : provider?.api ?? "",
                });
              }}
            >
              <option value="">— pick provider —</option>
              {providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.models.length})
                </option>
              ))}
            </select>
          )}
        </label>
        <label className="block">
          <span className="text-xs text-muted-foreground">Model</span>
          {catalogUnavailable ? (
            <input
              type="text"
              className="mt-1 w-full rounded border border-border bg-background px-2 py-1 font-mono text-sm text-foreground"
              data-testid="model-input"
              placeholder="e.g. gpt-4o-mini, claude-3-5-sonnet-20240620"
              value={value.model_id}
              onChange={(e) => onChange({ ...value, model_id: e.target.value })}
            />
          ) : (
            <select
              className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
              data-testid="model-select"
              value={currentModelKnown ? value.model_id : ""}
              onChange={(e) =>
                onChange({ ...value, model_id: e.target.value })
              }
              disabled={!selectedProvider}
            >
              <option value="">
                {selectedProvider
                  ? "— pick model —"
                  : "(pick a provider first)"}
              </option>
              {modelList.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} — {m.id}
                </option>
              ))}
              {value.model_id && !currentModelKnown ? (
                <option value={value.model_id} disabled>
                  {value.model_id} (not in catalog)
                </option>
              ) : null}
            </select>
          )}
        </label>
      </div>
      <label className="block">
        <span className="text-xs text-muted-foreground">Base URL</span>
        <input
          type="text"
          className="mt-1 w-full rounded border border-border bg-background px-2 py-1 font-mono text-xs text-foreground"
          placeholder="https://api.openrouter.ai/api/v1"
          data-testid="base-url-input"
          value={value.base_url}
          onChange={(e) => onBaseUrlChange(e.target.value)}
        />
      </label>
    </div>
  );
}
