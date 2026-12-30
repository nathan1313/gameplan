/**
 * /profiles — profile editor.
 *
 * Lists profiles from profilesLoader (backed by the Tauri
 * list_profiles command over ~/.gameplan/profiles, #53). Selecting
 * a profile opens the editor on the right.
 *
 * Substring search across name / display_name / model_id, with
 * keyboard shortcuts ( `/` to focus, `Esc` to clear+blur,
 * `Enter` to select the first match). See v3-profile-search.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { listProfiles, type Profile } from "../lib/profilesLoader";
import { planUsage } from "../lib/planLoader";
import { ProfileEditor } from "../components/ProfileEditor";
import { ProfileChatPanel } from "../components/ProfileChatPanel";

function matches(profile: Profile, q: string): boolean {
  if (!q) return true;
  const needle = q.toLowerCase();
  const haystacks = [
    profile.name,
    profile.display_name ?? "",
    profile.model_id ?? "",
  ];
  return haystacks.some((h) => h.toLowerCase().includes(needle));
}

export default function Profiles() {
  const [searchParams] = useSearchParams();
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [usage, setUsage] = useState<Record<string, string[]>>({});
  const [selected, setSelected] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  // ?q= seeds the search (command palette jumps here).
  const [query, setQuery] = useState(() => searchParams.get("q") ?? "");
  const [chatMode, setChatMode] = useState(false);
  const searchRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    listProfiles()
      .then((names) => {
        if (cancelled) return;
        setProfiles(names);
        if (names.length > 0) setSelected(names[0]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    // Usage map: which plans reference each profile. Independent
    // load — a plans-dir problem must not blank the profile list.
    planUsage()
      .then((map) => {
        if (!cancelled) setUsage(map);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  // `/` shortcut: focus search from anywhere on the page.
  // Skip when an editable element already has focus.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key !== "/") return;
      const target = e.target as HTMLElement | null;
      if (target) {
        const tag = target.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || target.isContentEditable) {
          return;
        }
      }
      e.preventDefault();
      searchRef.current?.focus();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const filtered = useMemo(
    () => profiles.filter((p) => matches(p, query)),
    [profiles, query],
  );

  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
      <div className="md:col-span-1 space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-2xl font-bold">Profiles</h2>
          <button
            type="button"
            className="rounded bg-blue-600 px-3 py-1 text-sm font-semibold text-white hover:bg-blue-700"
            onClick={() => setChatMode(true)}
            data-testid="new-profile-chat"
          >
            + New via chat
          </button>
        </div>
        <input
          ref={searchRef}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setQuery("");
              e.currentTarget.blur();
            } else if (e.key === "Enter" && filtered.length > 0 && !selected) {
              setSelected(filtered[0]);
            }
          }}
          placeholder="Search (press / to focus)"
          data-testid="profile-search"
          className="w-full rounded border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground"
        />
        {loading ? (
          <p className="text-muted-foreground" data-testid="profiles-loading">loading...</p>
        ) : profiles.length === 0 ? (
          <p className="text-muted-foreground" data-testid="profiles-empty">(no profiles)</p>
        ) : filtered.length === 0 ? (
          <p className="text-muted-foreground" data-testid="profiles-no-matches">
            No profiles match &quot;{query}&quot;
          </p>
        ) : (
          <ul className="space-y-1" data-testid="profile-list">
            {filtered.map((p) => (
              <li key={p.name}>
                <button
                  type="button"
                  className={
                    "w-full rounded px-3 py-2 text-left text-sm " +
                    (selected?.name === p.name
                      ? "bg-blue-600 text-white"
                      : "bg-card text-foreground hover:bg-secondary")
                  }
                  data-testid="profile-list-item"
                  data-profile-name={p.name}
                  onClick={() => setSelected(p)}
                >
                  <div className="font-medium">{p.display_name ?? p.name}</div>
                  {p.model_id && (
                    <div className="text-xs opacity-75">{p.model_id}</div>
                  )}
                  <div className="text-xs opacity-60" data-testid={`profile-usage-${p.name}`}>
                    {usage[p.name] && usage[p.name].length > 0
                      ? `used by: ${usage[p.name].join(", ")}`
                      : "unused"}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="md:col-span-2">
        {chatMode ? (
          <ProfileChatPanel
            onCreated={(name) => {
              // Refresh the list, open the new profile in the editor.
              listProfiles().then((names) => {
                setProfiles(names);
                const created = names.find((p) => p.name === name) ?? null;
                setSelected(created ?? (names.length > 0 ? names[0] : null));
              });
              setChatMode(false);
            }}
          />
        ) : (
          <ProfileEditor
            profile={selected}
            onSaved={() => {
              listProfiles().then((names) => {
                setProfiles(names);
              });
            }}
            onDeleted={() => {
              listProfiles().then((names) => {
                setProfiles(names);
                setSelected(names.length > 0 ? names[0] : null);
              });
            }}
          />
        )}
      </div>
    </div>
  );
}
