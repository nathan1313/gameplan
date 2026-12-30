/**
 * profileTemplate — substitute `{{state.*}}` variables in a
 * prompt template, and validate a Profile before save.
 *
 * The variable set is the one gameplan v1's hermes.py uses:
 *   {{state.repo}}         (e.g. "owner/repo")
 *   {{state.issue_number}} (e.g. "596")
 *   {{state.issue.title}}   (from the issue body)
 *   {{state.issue.body}}    (the full body)
 *   {{state.expected_branch}} (e.g. "gameplan/autofix-596-...")
 *
 * `renderTemplate` is a plain `{{key}}` replace — no Jinja
 * features. gameplan's hermes.py does the same thing inline.
 */

export interface IssueContext {
  repo: string;
  number: number;
  title: string;
  body: string;
  expected_branch?: string;
}

/** Replace every `{{state.<key>}}` placeholder with its value. */
export function renderTemplate(
  template: string,
  state: Partial<IssueContext> = {},
): string {
  return template
    .replace(/\{\{\s*state\.repo\s*\}\}/g, state.repo ?? "")
    .replace(/\{\{\s*state\.issue_number\s*\}\}/g, state.number?.toString() ?? "")
    .replace(/\{\{\s*state\.expected_branch\s*\}\}/g, state.expected_branch ?? "")
    .replace(/\{\{\s*state\.issue\.title\s*\}\}/g, state.title ?? "")
    .replace(/\{\{\s*state\.issue\.body\s*\}\}/g, state.body ?? "");
}

export interface HiveForValidation {
  manager: string;
  workers: Array<{ profile: string; role: string }>;
  max_rounds?: number;
}

export interface ProfileForValidation {
  name: string;
  model_provider: string;
  model_id: string;
  base_url?: string;
  /** Optional cap; null/undefined skips budget validation entirely. */
  budget_usd?: number | null;
  system_prompt: string;
  prompt_template: string;
  /** Present iff hive mode: model fields are NOT required then. */
  hive?: HiveForValidation | null;
}

export interface ValidationError {
  field: keyof ProfileForValidation;
  message: string;
}

/**
 * Validate a profile before save. Empty required fields, bad URLs,
 * negative budget. Hive profiles skip the model requirement but
 * must name a manager and at least one worker. Returns [] when
 * valid.
 */
export function validateProfile(
  p: ProfileForValidation,
): ValidationError[] {
  const errors: ValidationError[] = [];
  if (p.name.trim().length === 0) {
    errors.push({ field: "name", message: "name is required" });
  }
  if (p.hive) {
    if (p.hive.manager.trim().length === 0) {
      errors.push({ field: "hive", message: "hive manager is required" });
    }
    if (p.hive.workers.filter((w) => w.profile.trim().length > 0).length === 0) {
      errors.push({ field: "hive", message: "hive requires at least one worker" });
    }
    if (p.hive.max_rounds !== undefined && p.hive.max_rounds < 1) {
      errors.push({ field: "hive", message: "hive max_rounds must be >= 1" });
    }
  } else {
    if (p.model_provider.trim().length === 0) {
      errors.push({ field: "model_provider", message: "model_provider is required" });
    }
    if (p.model_id.trim().length === 0) {
      errors.push({ field: "model_id", message: "model_id is required" });
    }
  }
  if (p.system_prompt.trim().length === 0) {
    errors.push({
      field: "system_prompt",
      message: "system_prompt is required",
    });
  }
  if (p.prompt_template.trim().length === 0) {
    errors.push({
      field: "prompt_template",
      message: "prompt_template is required",
    });
  }
  if (p.budget_usd != null) {
    if (typeof p.budget_usd !== "number" || Number.isNaN(p.budget_usd)) {
      errors.push({ field: "budget_usd", message: "budget_usd must be a number" });
    } else if (p.budget_usd < 0) {
      errors.push({ field: "budget_usd", message: "budget_usd must be >= 0" });
    }
  }
  if (p.base_url && p.base_url.trim().length > 0) {
    // Cheap URL parse: must start with http(s):// and have a host.
    try {
      const u = new URL(p.base_url);
      if (!/^https?:$/.test(u.protocol)) {
        errors.push({
          field: "base_url",
          message: "base_url must be an http(s) URL",
        });
      }
    } catch {
      errors.push({ field: "base_url", message: "base_url is not a valid URL" });
    }
  }
  return errors;
}

/** Reference parser for "owner/repo#123" — the only shape the
 * preview panel accepts. */
export function parseIssueRef(ref: string): IssueContext | null {
  const m = /^([^/\s]+)\/([^/\s]+)#(\d+)$/.exec(ref.trim());
  if (!m) return null;
  return { repo: `${m[1]}/${m[2]}`, number: parseInt(m[3], 10), title: "", body: "" };
}
