/**
 * openspecLoader — one-shot data fetcher for the dashboard route.
 *
 * Wraps the per-command wrappers in `openspec.ts` so the React
 * side has one async entry point to populate the whole screen.
 * Returns the raw shapes; the route is responsible for sorting /
 * grouping.
 */

import {
  currentVersion,
  latestVersion,
  listChanges,
  listSpecs,
  type ChangeListResponse,
  type SpecListResponse,
} from "./openspec";

export interface DashboardData {
  changes: ChangeListResponse;
  specs: SpecListResponse;
  currentVersion: string;
  latestVersion: string;
}

export interface LoaderError {
  message: string;
  /** Which call failed, for the UI to highlight a specific section. */
  stage: "listChanges" | "listSpecs" | "currentVersion" | "latestVersion";
}

export async function loadDashboard(root?: string): Promise<DashboardData> {
  // The four calls are independent. Run them in parallel.
  const [changesResult, specsResult, currentResult, latestResult] =
    await Promise.allSettled([
      listChanges(root),
      listSpecs(root),
      currentVersion(),
      latestVersion(),
    ]);

  const err = (r: PromiseSettledResult<unknown>, stage: LoaderError["stage"]): LoaderError | null => {
    if (r.status === "rejected") {
      const msg = r.reason instanceof Error ? r.reason.message : String(r.reason);
      return { message: msg, stage };
    }
    return null;
  };

  // First failing stage wins; the dashboard can render partial
  // data with the error pinned to the failing section.
  const failures = [
    err(changesResult, "listChanges"),
    err(specsResult, "listSpecs"),
    err(currentResult, "currentVersion"),
    err(latestResult, "latestVersion"),
  ].filter((e): e is LoaderError => e !== null);

  if (failures.length > 0) {
    throw failures[0];
  }

  return {
    changes: (changesResult as PromiseFulfilledResult<ChangeListResponse>).value,
    specs: (specsResult as PromiseFulfilledResult<SpecListResponse>).value,
    currentVersion: (currentResult as PromiseFulfilledResult<string>).value,
    latestVersion: (latestResult as PromiseFulfilledResult<string>).value,
  };
}
