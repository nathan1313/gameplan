/**
 * ChangeCard — one row in the /openspec dashboard changes list.
 * Clicking the name navigates to /openspec/editor/:name.
 */

import { Link } from "react-router-dom";

import { StatusPill } from "./StatusPill";
import { relativeTime } from "../lib/relativeTime";
import type { ChangeListEntry } from "../lib/openspec";

interface ChangeCardProps {
  change: ChangeListEntry;
}

export function ChangeCard({ change }: ChangeCardProps) {
  const progressLabel =
    change.totalTasks === 0
      ? "no tasks"
      : `${change.completedTasks}/${change.totalTasks} tasks`;

  return (
    <Link
      to={`/openspec/editor/${encodeURIComponent(change.name)}`}
      className="block rounded border border-border bg-card p-3 hover:border-blue-500 hover:bg-secondary"
      data-testid="change-card"
      data-change-name={change.name}
    >
      <div className="flex items-center justify-between gap-3">
        <span
          className="font-mono text-sm font-semibold text-foreground"
          data-testid="change-card-name"
        >
          {change.name}
        </span>
        <StatusPill status={change.status} />
      </div>
      <div className="mt-2 flex items-center gap-3 text-xs text-muted-foreground">
        <span data-testid="change-card-progress">{progressLabel}</span>
        <span aria-hidden>•</span>
        <span data-testid="change-card-modified">
          {relativeTime(change.lastModified)}
        </span>
      </div>
    </Link>
  );
}
