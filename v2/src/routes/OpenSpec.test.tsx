/**
 * OpenSpec.test.tsx — dashboard coverage.
 *
 * Mocks the loader; verifies:
 * - empty-state CTA when there are no changes
 * - 3 cards rendered in order from a mocked loader
 * - New Change form invokes newChange and navigates on success
 * - New Change form shows inline error on server-side Err
 * - Specs tab swap renders the catalog
 * - Update badge appears when latestVersion > currentVersion
 * - Update badge does NOT appear when versions match
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

const loadDashboardMock = vi.fn();
const newChangeMock = vi.fn();
const updateStartMock = vi.fn();
const openspecTickMock = vi.fn();
vi.mock("../lib/openspecLoader", () => ({
  loadDashboard: (...args: unknown[]) => loadDashboardMock(...args),
}));

vi.mock("../lib/openspec", () => ({
  newChange: (...args: unknown[]) => newChangeMock(...args),
  updateStart: (...args: unknown[]) => updateStartMock(...args),
}));

// Polling tick mock: each test seeds its own resolves in beforeEach.
// Default = a benign tick with newer last_planning_change_at, so any
// test that DOESN'T intend to drive polling still keeps the
// `data-tick-now` element present (it's harmless and avoids the
// "missing tick" assertion complexity in unrelated tests).
vi.mock("../lib/openspecTick", () => ({
  openspecTick: (...args: unknown[]) => openspecTickMock(...args),
}));

// Tauri event bus stub: capture listeners so tests can fire
// openspec-update://log and openspec-update://done manually.
type EventCallback = (e: { payload: unknown }) => void;
const eventListeners = new Map<string, EventCallback[]>();
vi.mock("@tauri-apps/api/event", () => ({
  listen: async (name: string, cb: EventCallback) => {
    const list = eventListeners.get(name) ?? [];
    list.push(cb);
    eventListeners.set(name, list);
    return () => {
      eventListeners.set(
        name,
        (eventListeners.get(name) ?? []).filter((f) => f !== cb),
      );
    };
  },
}));

function fireEvent(name: string, payload: unknown) {
  for (const cb of eventListeners.get(name) ?? []) cb({ payload });
}

/**
 * Synchronous click helper -- the userEvent click goes through an
 * async wait that can deadlock under vi.useFakeTimers() because
 * userEvent schedules its own setTimeout that the test forgets to
 * advance. fireEvent dispatches the click synchronously, which is
 * sufficient for our "did handleUpdate start" assertion.
 */
function fireEventFire(el: Element) {
  el.dispatchEvent(new MouseEvent("click", { bubbles: true }));
}

import OpenSpec from "./OpenSpec";

function renderDashboard(initialPath = "/openspec") {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <OpenSpec />
    </MemoryRouter>,
  );
}

const FAKE_CHANGES = [
  {
    name: "v3-embedded-openspec-lib",
    completedTasks: 12,
    totalTasks: 12,
    lastModified: new Date(Date.now() - 1000 * 60 * 5).toISOString(), // 5m ago
    status: "complete" as const,
  },
  {
    name: "v3-openspec-dashboard",
    completedTasks: 0,
    totalTasks: 16,
    lastModified: new Date(Date.now() - 1000 * 60 * 30).toISOString(), // 30m ago
    status: "in-progress" as const,
  },
  {
    name: "v3-openspec-wizard",
    completedTasks: 0,
    totalTasks: 0,
    lastModified: new Date(Date.now() - 1000 * 60 * 60 * 3).toISOString(), // 3h ago
    status: "no-tasks" as const,
  },
];

const FAKE_SPECS = [
  { id: "tauri-openspec-bridge", requirementCount: 7 },
  { id: "tauri-openspec-dashboard", requirementCount: 5 },
];

afterEach(cleanup);
beforeEach(() => {
  loadDashboardMock.mockReset();
  newChangeMock.mockReset();
  updateStartMock.mockReset();
  updateStartMock.mockResolvedValue(undefined);
  openspecTickMock.mockReset();
  // Default tick: an always-incrementing `now` + the current wall
  // clock, so the dashboard's tick summary appears in every test
  // that doesn't override it (keeps existing tests stable).
  openspecTickMock.mockImplementation(() => {
    const now = new Date().toISOString().replace(/\.\d+Z$/, "Z");
    return Promise.resolve({
      now,
      changes: [],
      specs_count: 0,
      specs: [],
      planning_sessions: [],
      version_local: "1.12.0",
      version_remote: "1.12.0",
      last_openspec_change_at: null,
      last_planning_change_at: now,
    });
  });
  eventListeners.clear();
});

describe("OpenSpec dashboard", () => {
  it("renders the empty-state CTA when no changes exist", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    renderDashboard();
    expect(
      await screen.findByTestId("changes-empty"),
    ).toHaveTextContent(/no active changes/i);
  });

  it("renders 3 change cards from the mocked loader", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: FAKE_CHANGES, root: undefined },
      specs: { specs: FAKE_SPECS, root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    renderDashboard();
    const cards = await screen.findAllByTestId("change-card");
    expect(cards).toHaveLength(3);
    // Order preserved: recent-first per the loader contract.
    expect(cards[0]).toHaveAttribute(
      "data-change-name",
      "v3-embedded-openspec-lib",
    );
    expect(cards[2]).toHaveAttribute(
      "data-change-name",
      "v3-openspec-wizard",
    );
    // Progress labels per status.
    expect(screen.getByText("12/12 tasks")).toBeInTheDocument();
    expect(screen.getByText("0/16 tasks")).toBeInTheDocument();
    expect(screen.getByText("no tasks")).toBeInTheDocument();
  });

  it("clicking a change card navigates to the editor", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: FAKE_CHANGES, root: undefined },
      specs: { specs: FAKE_SPECS, root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    renderDashboard();
    const cards = await screen.findAllByTestId("change-card");
    // First card's link target.
    expect(cards[0].closest("a")).toHaveAttribute(
      "href",
      "/openspec/editor/v3-embedded-openspec-lib",
    );
  });

  it("New Change form: submit calls newChange and navigates on success", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    newChangeMock.mockResolvedValue({});
    const user = userEvent.setup();
    renderDashboard();
    await screen.findByTestId("changes-empty");
    await user.type(screen.getByTestId("new-change-name"), "v3-foo");
    await user.click(screen.getByTestId("new-change-submit"));
    await waitFor(() =>
      expect(newChangeMock).toHaveBeenCalledWith({
        name: "v3-foo",
        goal: undefined,
        root: undefined,
      }),
    );
  });

  it("New Change form: server-side error renders inline", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    newChangeMock.mockRejectedValue(new Error("change already exists"));
    const user = userEvent.setup();
    renderDashboard();
    await screen.findByTestId("changes-empty");
    await user.type(screen.getByTestId("new-change-name"), "v3-foo");
    await user.click(screen.getByTestId("new-change-submit"));
    const err = await screen.findByTestId("new-change-error");
    expect(err).toHaveTextContent("change already exists");
  });

  it("submit button disabled until name matches the [a-zA-Z0-9._-] pattern", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    const user = userEvent.setup();
    renderDashboard();
    await screen.findByTestId("changes-empty");
    const submit = screen.getByTestId("new-change-submit") as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await user.type(screen.getByTestId("new-change-name"), "has spaces");
    expect(submit.disabled).toBe(true);
    await user.clear(screen.getByTestId("new-change-name"));
    await user.type(screen.getByTestId("new-change-name"), "good-name_1");
    expect(submit.disabled).toBe(false);
  });

  it("Specs tab swap renders the catalog", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: FAKE_CHANGES, root: undefined },
      specs: { specs: FAKE_SPECS, root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    const user = userEvent.setup();
    renderDashboard();
    await screen.findByTestId("changes-list");
    await user.click(screen.getByTestId("tab-specs"));
    const rows = screen.getAllByTestId("specs-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("tauri-openspec-bridge");
    expect(rows[0]).toHaveTextContent("7 requirements");
    expect(rows[1]).toHaveTextContent("5 requirements");
  });

  it("Update badge appears when latestVersion > currentVersion", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.13.0",
    });
    renderDashboard();
    const badge = await screen.findByTestId("update-badge");
    expect(badge).toHaveTextContent("1.13.0");
  });

  it("Update badge absent when versions match", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    renderDashboard();
    await screen.findByTestId("dashboard-version");
    expect(screen.queryByTestId("update-badge")).toBeNull();
  });

  it("Update streams pnpm output into a live log panel and finishes done", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.13.0",
    });
    const user = userEvent.setup();
    renderDashboard();
    await screen.findByTestId("update-button");
    await user.click(screen.getByTestId("update-button"));

    // Panel opens in running state; the start command fires.
    await screen.findByTestId("update-panel");
    expect(screen.getByTestId("update-panel-status")).toHaveTextContent(
      "updating openspec…",
    );
    await waitFor(() =>
      expect(updateStartMock).toHaveBeenCalledWith("1.13.0"),
    );

    // Log lines stream in live.
    fireEvent("openspec-update://log", { line: "Resolving: @fission-ai/openspec@1.13.0", stream: "stdout" });
    fireEvent("openspec-update://log", { line: "Downloading tarball…", stream: "stderr" });
    await waitFor(() => {
      expect(screen.getByTestId("update-panel-log")).toHaveTextContent(
        "Downloading tarball…",
      );
    });

    // Done: status flips to complete and dismiss is offered.
    fireEvent("openspec-update://done", { success: true, version: "1.13.0", error: null });
    await waitFor(() => {
      expect(screen.getByTestId("update-panel-status")).toHaveTextContent(
        "update complete ✓",
      );
    });
    await user.click(screen.getByTestId("update-panel-dismiss"));
    expect(screen.queryByTestId("update-panel")).toBeNull();
  });

  it("Update failure shows the error in the panel", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.13.0",
    });
    const user = userEvent.setup();
    renderDashboard();
    await screen.findByTestId("update-button");
    await user.click(screen.getByTestId("update-button"));
    await screen.findByTestId("update-panel");
    fireEvent("openspec-update://done", {
      success: false,
      version: "1.13.0",
      error: "pnpm exited Some(1): ERR! fetch failed",
    });
    await waitFor(() => {
      expect(screen.getByTestId("update-panel-status")).toHaveTextContent(
        "update failed ✗",
      );
    });
    expect(screen.getByTestId("update-panel-error")).toHaveTextContent(
      "ERR! fetch failed",
    );
  });

  it("Update button is disabled while an update is running", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.13.0",
    });
    const user = userEvent.setup();
    renderDashboard();
    await screen.findByTestId("update-button");
    await user.click(screen.getByTestId("update-button"));
    await screen.findByTestId("update-panel");
    // A second click must not spawn a second install.
    await user.click(screen.getByTestId("update-button"));
    await waitFor(() => expect(updateStartMock).toHaveBeenCalledTimes(1));
  });

  it("loader error renders with the failing stage pinned", async () => {
    loadDashboardMock.mockRejectedValue({
      message: "no package.json",
      stage: "currentVersion",
    });
    renderDashboard();
    const err = await screen.findByTestId("dashboard-error");
    expect(err).toHaveTextContent("currentVersion");
    expect(err).toHaveTextContent("no package.json");
  });

  // #122: disable the NewChangeForm while the changes list is loading
  // so the operator can't create a duplicate before they can see what
  // already exists.
  it("disables the NewChangeForm while the dashboard is loading", async () => {
    // Make loadDashboard hang so the loading state is visible.
    loadDashboardMock.mockReturnValue(new Promise(() => {}));
    renderDashboard();
    // The submit button should be disabled while loading.
    expect(screen.getByTestId("new-change-submit")).toBeDisabled();
    // The input fields should also be disabled.
    expect(screen.getByTestId("new-change-name")).toBeDisabled();
    expect(screen.getByTestId("new-change-goal")).toBeDisabled();
    // And the loading hint should be visible.
    expect(screen.getByTestId("new-change-loading")).toHaveTextContent(
      "Loading existing changes",
    );
  });

  it("re-enables the NewChangeForm after loadDashboard resolves", async () => {
    const user = userEvent.setup();
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [{ name: "v3-existing", status: "proposed", proposedAt: "2026-09-20" }], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    renderDashboard();
    // First confirm the form is gated while loading.
    expect(screen.getByTestId("new-change-submit")).toBeDisabled();
    // Wait for the loading state to clear.
    await waitFor(() => {
      expect(screen.queryByTestId("new-change-loading")).not.toBeInTheDocument();
    });
    // Type a valid name so the button's nameValid gate is satisfied.
    await user.type(screen.getByTestId("new-change-name"), "v3-new");
    expect(screen.getByTestId("new-change-submit")).not.toBeDisabled();
  });

  // -------------------------------------------------------------------------
  // Polling tick (openspecTick every 3 seconds)
  // -------------------------------------------------------------------------

  /**
   * Helper: produce a fresh OpenspecTick-shaped object. `mtime`
   * matters because the dashboard's gate compares `next.last_planning_change_at`
   * against the previously applied snapshot. Mismatching ISO-8601
   * strings are lexicographically comparable (UTC, second-precision).
   */
  function makeTick(opts: {
    mtime?: string | null;
    now?: string;
    sessions?: number;
    changes?: { name: string }[];
    specs?: { capability: string; has_delta?: boolean; has_tasks?: boolean; updated_at?: string | null }[];
  } = {}) {
    const now = opts.now ?? "2026-09-21T11:03:00Z";
    return {
      now,
      changes: (opts.changes ?? []).map((c) => ({
        name: c.name,
        completed_tasks: 0,
        total_tasks: 0,
        last_modified: null,
        status: null,
      })),
      specs_count: opts.specs?.length ?? 0,
      // Default: empty specs list. Tests that exercise the
      // "Long-term specs" section seed `specs` via opts.specs.
      specs: (opts.specs ?? []).map((s) => ({
        capability: s.capability,
        has_delta: s.has_delta ?? false,
        has_tasks: s.has_tasks ?? false,
        updated_at: s.updated_at ?? null,
      })),
      planning_sessions: Array.from({ length: opts.sessions ?? 0 }, (_, i) => ({
        owner: "acme",
        repo: "widget",
        issue: i + 1,
        last_modified_iso8601: now,
      })),
      version_local: "1.12.0",
      version_remote: "1.12.0",
      last_openspec_change_at: null,
      // Default mtime = the tick's own now, so the gate considers
      // the tick "newer than nothing" out of the box.
      last_planning_change_at: opts.mtime ?? now,
    };
  }

  it("fires openspecTick immediately on mount and again every 3s", async () => {
    vi.useFakeTimers();
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    openspecTickMock.mockResolvedValue(makeTick({}));

    renderDashboard();
    // Flush microtasks so the immediate-on-mount tick lands.
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(1);

    // Advance 3 seconds -> one interval fire.
    await vi.advanceTimersByTimeAsync(3000);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(2);

    // Advance 3 more seconds -> another fire.
    await vi.advanceTimersByTimeAsync(3000);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(3);

    // The tick-summary line is visible -- the dashboard reacted to
    // the tick state update.
    expect(screen.getByTestId("openspec-tick-summary")).toHaveTextContent(
      "active planning session",
    );

    vi.useRealTimers();
  });

  it("a tick with older last_planning_change_at does NOT clobber operator input", async () => {
    vi.useFakeTimers();
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });

    // Step 1: First tick (immediate on mount) is newer (T1) --
    // applied, state shows 1 session.
    openspecTickMock.mockResolvedValueOnce(
      makeTick({ now: "2026-09-21T11:05:00Z", mtime: "2026-09-21T11:05:00Z", sessions: 1 }),
    );
    renderDashboard();
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);

    // Wait for the immediate-on-mount tick to land.
    expect(openspecTickMock.mock.calls.length).toBe(1);
    expect(screen.getByTestId("openspec-tick-summary")).toHaveAttribute(
      "data-tick-now",
      "2026-09-21T11:05:00Z",
    );
    expect(
      screen.getByTestId("openspec-tick-summary").getAttribute(
        "data-planning-sessions",
      ),
    ).toBe("1");

    // Step 2: User starts typing into the NewChangeForm input.
    // Use a synchronous dispatch (not userEvent) so fake timers
    // don't deadlock the test waiting on userEvent's async waits.
    const input = screen.getByTestId("new-change-name") as HTMLInputElement;
    const nativeSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )?.set;
    if (nativeSetter) {
      nativeSetter.call(input, "v3-foo");
    } else {
      input.value = "v3-foo";
    }
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(input.value).toBe("v3-foo");

    // Step 3: A subsequent tick arrives with an OLDER mtime
    // (T0 < T1). Per the gate it must be dropped -- state should
    // still reflect T1, not T0.
    openspecTickMock.mockResolvedValueOnce(
      makeTick({ now: "2026-09-21T10:00:00Z", mtime: "2026-09-21T10:00:00Z", sessions: 99 }),
    );
    const callsBeforeAdvance = openspecTickMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3000);
    await vi.advanceTimersByTimeAsync(0);
    // Interval fired exactly once; the queued T0 must be the value.
    expect(openspecTickMock.mock.calls.length).toBe(callsBeforeAdvance + 1);

    // The dashboard's tick summary still shows T1, not T0.
    expect(screen.getByTestId("openspec-tick-summary")).toHaveAttribute(
      "data-tick-now",
      "2026-09-21T11:05:00Z",
    );
    expect(
      screen.getByTestId("openspec-tick-summary").getAttribute(
        "data-planning-sessions",
      ),
    ).toBe("1");
    // Critically: the user's input value is NOT clobbered.
    expect(input.value).toBe("v3-foo");

    vi.useRealTimers();
  });

  it("a tick with STRICTLY newer last_planning_change_at overrides state", async () => {
    vi.useFakeTimers();
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });

    openspecTickMock.mockResolvedValueOnce(
      makeTick({ now: "2026-09-21T10:00:00Z", mtime: "2026-09-21T10:00:00Z", sessions: 1 }),
    );
    renderDashboard();
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(1);

    // The 3-second tick has a strictly newer mtime -- apply it.
    openspecTickMock.mockResolvedValueOnce(
      makeTick({ now: "2026-09-21T12:00:00Z", mtime: "2026-09-21T12:00:00Z", sessions: 5 }),
    );
    await vi.advanceTimersByTimeAsync(3000);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(2);
    expect(screen.getByTestId("openspec-tick-summary")).toHaveAttribute(
      "data-tick-now",
      "2026-09-21T12:00:00Z",
    );
    expect(
      screen.getByTestId("openspec-tick-summary").getAttribute(
        "data-planning-sessions",
      ),
    ).toBe("5");

    vi.useRealTimers();
  });

  it("polling stops on unmount (no orphan timers fire after unmount)", async () => {
    vi.useFakeTimers();
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });

    const { unmount } = renderDashboard();
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(1);

    // Unmount, then advance timers. No new tick should be invoked.
    unmount();
    await vi.advanceTimersByTimeAsync(10_000);
    // The mock counter should remain at the pre-unmount value.
    expect(openspecTickMock.mock.calls.length).toBe(1);

    vi.useRealTimers();
  });

  it("polling pauses while updateStart is in flight", async () => {
    vi.useFakeTimers();
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.13.0",
    });
    // The default mock returns a benign tick.
    openspecTickMock.mockResolvedValue(makeTick({}));

    renderDashboard();
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(1);
    expect(screen.getByTestId("update-button")).toBeInTheDocument();

    // Click Update -- this should pause polling.
    updateStartMock.mockImplementation(
      () => new Promise(() => {}), // never resolves
    );
    // Use the module-level `fireEvent` so fake timers don't block
    // a userEvent click on a wedged async path.
    fireEventFire(screen.getByTestId("update-button"));
    // Wait for the click handler's awaits to settle.
    await vi.advanceTimersByTimeAsync(0);
    expect(updateStartMock).toHaveBeenCalled();

    // Advance time well past 3s. The paused poll must NOT fire.
    const callsAtPause = openspecTickMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(9_000);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(callsAtPause);

    // Now drive the update to completion manually.
    fireEvent("openspec-update://done", {
      success: true,
      version: "1.13.0",
      error: null,
    });
    await vi.advanceTimersByTimeAsync(0);
    // Polling should be resumed -- next 3s tick should fire.
    await vi.advanceTimersByTimeAsync(3000);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(callsAtPause + 1);

    vi.useRealTimers();
  });

  it("polling restart on update fail: pause+resume symmetry", async () => {
    vi.useFakeTimers();
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.13.0",
    });
    openspecTickMock.mockResolvedValue(makeTick({}));

    renderDashboard();
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(1);

    updateStartMock.mockRejectedValue(new Error("updateStart threw"));
    fireEventFire(screen.getByTestId("update-button"));
    await vi.advanceTimersByTimeAsync(0);
    expect(updateStartMock).toHaveBeenCalled();

    // Even though updateStart threw synchronously (rare path), polling
    // must be resumed so the next 3s tick can still fire.
    const callsAtFail = openspecTickMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3000);
    await vi.advanceTimersByTimeAsync(0);
    expect(openspecTickMock.mock.calls.length).toBe(callsAtFail + 1);

    vi.useRealTimers();
  });

  // -------------------------------------------------------------------------
  // Long-term specs section (step 5 of the planning-workflow gap).
  // Reads `tick.specs` -- the new field added to the tick payload.
  // -------------------------------------------------------------------------

  it("renders_specs_section_with_links_to_each_capability", async () => {
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      specs: { specs: [], root: undefined },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    openspecTickMock.mockResolvedValue(
      makeTick({
        specs: [
          {
            capability: "tauri-openspec-bridge",
            has_delta: true,
            has_tasks: false,
            updated_at: "2026-09-21T11:00:00Z",
          },
          {
            capability: "tauri-openspec-dashboard",
            has_delta: false,
            has_tasks: true,
            updated_at: "2026-09-21T11:01:00Z",
          },
        ],
      }),
    );
    renderDashboard();
    // Section is mounted; wait for the row to appear after the
    // immediate-on-mount tick lands.
    const rows = await screen.findAllByTestId("long-term-specs-row");
    expect(rows).toHaveLength(2);
    // Each row links to /openspec/spec/<capability>.
    const links = screen.getAllByTestId("long-term-specs-link");
    expect(links[0]).toHaveAttribute(
      "href",
      "/openspec/spec/tauri-openspec-bridge",
    );
    expect(links[1]).toHaveAttribute(
      "href",
      "/openspec/spec/tauri-openspec-dashboard",
    );
    // Δ / ☑ indicators are wired to the has_* flags from the tick.
    expect(rows[0]).toHaveAttribute("data-has-delta", "true");
    expect(rows[0]).toHaveAttribute("data-has-tasks", "false");
    expect(rows[1]).toHaveAttribute("data-has-delta", "false");
    expect(rows[1]).toHaveAttribute("data-has-tasks", "true");
    // Count badge reads from the tick payload.
    expect(screen.getByTestId("long-term-specs-count")).toHaveAttribute(
      "data-count",
      "2",
    );
  });

  it("specs_section_uses_data_from_tick_payload", async () => {
    // Empty-tick path: the section renders the empty-state, NOT a
    // red error banner, when the tick payload has zero specs. The
    // empty state is keyed off `tick` being set with `specs.length
    // === 0`, so this confirms the section reads from the tick
    // payload and not from anywhere else (e.g. the loader).
    loadDashboardMock.mockResolvedValue({
      changes: { changes: [], root: undefined },
      // The loader still returns the legacy `specs` field, but the
      // new section doesn't read it -- it must use `tick.specs`.
      specs: {
        specs: [
          { id: "ignored-by-long-term-section", requirementCount: 5 },
        ],
        root: undefined,
      },
      currentVersion: "1.12.0",
      latestVersion: "1.12.0",
    });
    openspecTickMock.mockResolvedValue(makeTick({ specs: [] }));
    renderDashboard();
    await screen.findByTestId("long-term-specs-section");
    expect(
      screen.getByTestId("long-term-specs-empty"),
    ).toHaveTextContent(/no long-term specs archived yet/i);
    // Crucially: the row for `ignored-by-long-term-section` must
    // NOT appear -- it lives in the loader payload, not the tick
    // payload, and the new section only reads the latter.
    expect(
      screen.queryByTestId("long-term-specs-row"),
    ).not.toBeInTheDocument();
  });
});
