/**
 * relativeTime — "3m ago" / "2h ago" / "4d ago" / "Mar 12" style
 * compact formatter for ISO timestamps. No date library — the only
 * callers (change list, run dashboard) want a glanceable label,
 * not a precise date.
 */

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

export function relativeTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso);
  if (isNaN(then.getTime())) return iso;
  const deltaMs = now.getTime() - then.getTime();
  if (deltaMs < 0) return "just now"; // future timestamps: just-now is friendlier than "-5m"
  const sec = Math.floor(deltaMs / 1000);
  if (sec < 45) return "just now";
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min}m ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  const day = Math.floor(hr / 24);
  if (day < 7) return `${day}d ago`;
  if (day < 30) return `${Math.floor(day / 7)}w ago`;
  // Older: fall back to "Mon DD"
  return `${MONTHS[then.getMonth()]} ${then.getDate()}`;
}
