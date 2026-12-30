/**
 * StatusPill — color-coded status badge for the runs dashboard.
 *
 * Color mapping per epic #12 body:
 *   running     = blue
 *   completed   = green
 *   failed      = red
 *   needs-human = yellow
 *   (any other) = gray
 *
 * The openspec-dashboard adds three change-status variants
 * (no-tasks / in-progress / complete) reusing the existing pill
 * shell; they map to gray / yellow / green respectively.
 *
 * Tailwind classes only (no inline styles) so theming flows through
 * the existing setup.
 */

interface StatusPillProps {
  status: string;
}

const COLOR_CLASSES: Record<string, string> = {
  running: "bg-blue-500 text-white",
  completed: "bg-green-500 text-white",
  failed: "bg-red-500 text-white",
  "needs-human": "bg-yellow-500 text-black",
  // Cancellation flow (#79): requested = orange (pending step
  // boundary), cancelled = gray (terminal).
  cancel_requested: "bg-orange-500 text-white",
  cancelled: "bg-slate-600 text-white",
  // openspec change-status variants
  "no-tasks": "bg-slate-500 text-white",
  "in-progress": "bg-yellow-500 text-black",
  complete: "bg-green-500 text-white",
};

const DEFAULT_CLASS = "bg-slate-500 text-white";

export function StatusPill({ status }: StatusPillProps) {
  const cls = COLOR_CLASSES[status] ?? DEFAULT_CLASS;
  return (
    <span
      className={`inline-block rounded px-2 py-0.5 text-xs font-semibold ${cls}`}
      data-testid="status-pill"
      data-status={status}
    >
      {status}
    </span>
  );
}