/**
 * IssueRow — one row in the issue browser.
 *
 * Renders the selection checkbox, issue metadata (number, title,
 * labels, age) plus a "Plan" link to the guided openspec planning
 * session (/issues/plan?repo=…&number=…). The repo column moved
 * up to the group header (issues are grouped by project).
 */

import { Link } from "react-router-dom";

import type { Issue } from "../lib/issuesLoader";

interface IssueRowProps {
  issue: Issue;
  selected: boolean;
  onToggle: () => void;
}

export function IssueRow({ issue, selected, onToggle }: IssueRowProps) {
  const planHref = `/issues/plan?repo=${encodeURIComponent(issue.repo)}&number=${issue.number}`;

  return (
    <tr
      className="border-b border-border hover:bg-card"
      data-testid="issue-row"
      data-issue-number={issue.number}
    >
      <td className="px-3 py-2">
        <input
          type="checkbox"
          data-testid="issue-checkbox"
          checked={selected}
          onChange={onToggle}
        />
      </td>
      <td className="px-3 py-2 font-mono text-xs">#{issue.number}</td>
      <td className="px-3 py-2" data-testid="issue-title">
        {issue.title}
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap gap-1">
          {issue.labels.map((l) => (
            <span
              key={l}
              className="rounded bg-secondary px-2 py-0.5 text-xs"
            >
              {l}
            </span>
          ))}
        </div>
      </td>
      <td className="px-3 py-2 text-xs text-muted-foreground">{issue.age}</td>
      <td className="px-3 py-2">
        <Link
          to={planHref}
          className="rounded bg-blue-600 px-3 py-1 text-xs font-semibold text-white hover:bg-blue-700"
          data-testid="plan-button"
        >
          Plan
        </Link>
      </td>
    </tr>
  );
}
